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
        return [json.loads(p.read_text()) for p in sorted(d.glob("*.json"))] if d.exists() else []

    def head(self) -> str:
        return _git(self.wt, "rev-parse", "HEAD")

    def launch_worker(self, *, commit: bool = True, completion: bool = True, files: dict | None = None) -> dict:
        d, codex = self.mod("dispatch"), self.mod("_dispatch_codex")
        completion_path = d._records_dir(self.home) / "codex" / f"completion-{time.time_ns()}.json"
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
        meta = {"branch": BRANCH, "issue": 7, "phase": "execute", "tier": 2, "model": "m", "worktree": str(self.wt),
                "harness": "codex", "publisher": "controller", "result": str(completion_path),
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

    def tick(self, *, driver: str = "", full: bool = False) -> subprocess.CompletedProcess:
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
                              env=_env(), timeout=600)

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
    "after-report": ("import report\norig_w = report.write_report\n"
                     "report.write_report = lambda *a, **k: (orig_w(*a, **k), os._exit(137))\n"),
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
    assert [x["kind"] for x in p.journal()] == ["intent", "outcome", "report"]
    assert p.holds() == []  # no publish hold and no U2.4 exit hold
    _assert_i3(p)
    p.tick()
    assert len(p.pushed()) == 1 and [x["kind"] for x in p.journal()] == ["intent", "outcome", "report"]


@pytest.mark.parametrize("fault, first, then", [
    ("after-intent", "start", "reported"),       # intent only, ref unchanged: one fresh attempt
    ("after-proof", "start", "reported"),        # the hook died after its proof: git refused, retry
    ("after-outcome", "oid", "reported"),        # transport recorded: recover the report once
    ("after-report", "oid", "reported"),         # reported: nothing more
    ("after-transport", "oid", "hold"),          # green proof, remote == OID, no outcome: hold (I3)
])
def test_kill_after_each_write(project, fault, first, then):
    """[R]"""
    p = project()
    p.launch_worker()
    oid = p.head()
    driver = p.hook(after="exit 137") if fault == "after-proof" else KILL[fault]
    p.tick(driver=driver)
    assert _remote(p.bare) == (oid if first == "oid" else p.rec["start_head"])
    p.tick()
    if then == "reported":
        assert len(p.pushed()) == 1 and _remote(p.bare) == oid
    else:
        assert p.pushed() == [] and "transport-unrecorded" in p.hold_reasons()
    p.tick()
    assert len(p.pushed()) == (1 if then == "reported" else 0)
    _assert_i3(p)


def test_kill_after_the_report_claim_never_reports_twice(project):
    """[R] The claim row is the once-only key: a crash between it and the report line holds."""
    p = project()
    p.launch_worker()
    p.tick(driver=_exit_on_append("report", after=True))
    assert p.pushed() == []
    p.tick()
    p.tick()
    assert p.pushed() == [] and "report-claimed-not-visible" in p.hold_reasons()
    assert [x["kind"] for x in p.journal()].count("report") == 1


def test_a_crash_after_the_report_then_a_trimmed_stream_never_reports_twice(project):
    """[R] B1 finding 5: the once-only report is keyed in `publish.jsonl`, not in the trimmed
    report stream."""
    p = project()
    p.launch_worker()
    p.tick(driver=KILL["after-report"])
    assert len(p.pushed()) == 1
    report = p.mod("report")
    path = report.reports_path(p.home)
    filler = {"worker": "other", "state": "idle", "epoch": int(time.time()), "note": "", "model": "m"}
    for _ in range(report.MAX_REPORT_LINES + 1):  # the real writer's append, which trims
        report._append_report(path, filler)
    assert p.pushed() == []  # our line was trimmed away
    p.tick()
    p.tick()
    assert p.pushed() == [] and "report-claimed-not-visible" in p.hold_reasons()


# --- stop and veto at the pause points ---------------------------------------------------------

STOP = "d.stop(root, 'feat/x', force=True)"  # the real stop: branch lock, exit hold, record removal


def _veto(p: Project, *, waiting: Path | None = None, done: Path | None = None) -> str:
    """A veto as `owner_questions.veto()` writes it while the flag is armed (B2): the plan
    commit on the branch, under the branch lock."""
    pre = f"Path({str(waiting)!r}).write_text('1')\n" if waiting else ""
    post = f"Path({str(done)!r}).write_text(str(time.time()))\n" if done else ""
    return (f"import subprocess, time\n{pre}with d._review_slot_lock(root, 'feat/x'):\n"
            f"    acquired = time.time()\n"
            f"    subprocess.run(['git', '-C', {str(p.wt)!r}, 'commit', '-q', '--allow-empty', '-m', "
            f"'decision: veto q=1'], check=True)\n"
            + (f"Path({str(done)!r}).write_text(str(acquired))\n" if done else post))


def test_stop_before_transport_publishes_nothing(project):
    """[R]: no intent, no push."""
    p = project()
    p.launch_worker()
    driver = ("orig = d._review_slot_lock\nn = [0]\n"
              "def lock(r, b):\n    n[0] += 1\n    if n[0] == 1:\n        exec(" + repr(STOP) + ")\n"
              "    return orig(r, b)\nd._review_slot_lock = lock\n")
    p.tick(driver=driver)
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []
    assert not any(r["kind"] == "intent" for r in p.journal())


@pytest.mark.parametrize("what", ["stop", "veto"])
def test_stop_or_veto_in_the_hook_before_its_final_check_refuses_the_push(project, what):
    """[R]"""
    p = project()
    p.launch_worker()
    p.tick(driver=p.hook(before=p.py(STOP if what == "stop" else _veto(p))))
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []
    assert [x["verdict"] for x in p.proofs()] in (["revoked"], ["red"])
    _assert_i3(p)


def test_a_veto_during_the_final_authorization_waits_for_it_and_is_late(project):
    """[R] B1 finding 3: the final authorization holds the branch lock the veto takes. A veto
    that arrives while it runs commits only after it: the proof stands, git sends (I3: after
    the final check a veto cannot stop the transport), the report is withheld and held."""
    p = project()
    p.launch_worker()
    oid = p.head()
    waiting, done = p.tmp / "veto-waiting", p.tmp / "veto-done"
    veto = p.py(_veto(p, waiting=waiting, done=done))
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
    assert float(done.read_text()) >= proof_file.stat().st_mtime  # the veto waited for the authorization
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
    p.launch_worker()
    oid = p.head()
    p.tick(driver=p.hook(after=p.py(STOP if what == "stop" else _veto(p))))
    assert _remote(p.bare) == oid  # the late stop or veto did not stop the transport
    assert p.pushed() == []
    assert set(p.hold_reasons()) & {"stopped-after-transport", "revoked-after-transport"}
    _assert_i3(p)


@pytest.mark.parametrize("what", ["stop", "veto"])
def test_stop_or_veto_between_transport_and_report_withholds_the_report(project, what):
    """[R]"""
    p = project()
    p.launch_worker()
    oid = p.head()
    stmt = STOP if what == "stop" else _veto(p)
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
    p.tick(driver=KILL["after-intent"])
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
    _git(p.home, "remote", "set-url", "origin", str(p.tmp / "nowhere.git"))
    p.tick()
    assert "remote-unread" in p.hold_reasons() and p.journal() == []
    _git(p.home, "remote", "set-url", "origin", str(p.bare))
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
              "def rr(root, b):\n    n[0] += 1\n    return ('unread', None) if n[0] == 2 else orig_rr(root, b)\n"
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
    patch = (f"def _run(root_, lines, env, ran_):\n    ran_.update({ran!r})\n    return 0\n"
             f"pre_push._run = _run\n")
    p.tick(driver=p.hook(patch=patch))
    p.tick()
    p.tick()
    assert [x["verdict"] for x in p.proofs()] == [verdict]
    assert len([r for r in p.journal() if r["kind"] == "intent"]) == 1  # never re-run
    assert _remote(p.bare) == p.rec["start_head"] and p.pushed() == []
    assert f"frame-{verdict}" in p.hold_reasons()


def test_a_reused_green_without_the_receipt_binding_is_unknown(project):
    """[R] I4: without `checks.receipt_binding` a reused stamp may stem from an unattributed heal;
    with the binding armed the same reuse is green (`receipts.bound` first)."""
    p = project()
    ep = p.mod("execute_publish")
    line = type("L", (), {"remote_ref": "refs/heads/x", "remote_sha": "a" * 40, "local_sha": "b" * 40})
    ctx = {"ref": "refs/heads/x", "old": "a" * 40, "new": "b" * 40}
    assert ep.proof_verdict(p.home, ctx, [line], 0, set(), {"green": "tree-stamp", "binding": False})[0] == "unknown"
    (p.home / "docs/process/testing.local.json").write_text(json.dumps({"checks": {"receipt_binding": True}}))
    assert ep.proof_verdict(p.home, ctx, [line], 0, set(), {"green": "tree-stamp", "binding": True})[0] == "green"
    assert ep.proof_verdict(p.home, ctx, [line], 0, set(), {"green": "run", "binding": True,
                                                            "healed": True})[0] == "red"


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
    p.tick(driver=KILL["after-transport"])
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
    p.tick(driver=KILL["after-transport"])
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


def test_flag_off_the_tick_decides_as_the_base(project):
    """[P] A legacy supervised execute record (no publisher): no journal, no hold, no push."""
    p = project(flag=False)
    d = p.mod("dispatch")
    rec = p.launch_worker()
    rec.pop("publisher")
    rec.pop("result")
    d._write_record(p.home, BRANCH, rec)
    p.tick()
    assert not (p.queue / "publish.jsonl").exists() and p.pushed() == []
    assert [h for h in p.holds() if h.get("source") == "publish"] == []
    assert _remote(p.bare) == rec["start_head"]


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
    """[R] A pre-push hook that is neither the standalone guard nor absent (a pre-commit chain)
    keeps the legacy route: the pinned hook would replace it."""
    out = _e2e(render, tmp_path, flag=True, hook="#!/bin/sh\n# pre-commit framework\nexit 0\n")
    rec, _ = _start_execute(out, tmp_path)
    assert "publisher" not in rec and "result" not in rec
    assert "Do not push" not in (tmp_path / "prompt.txt").read_text()


def test_launch_with_the_flag_off_is_the_base(render, tmp_path):
    """[P]"""
    out = _e2e(render, tmp_path, flag=False)
    rec, _ = _start_execute(out, tmp_path)
    assert "publisher" not in rec and "result" not in rec
    assert "Do not push" not in (tmp_path / "prompt.txt").read_text()
