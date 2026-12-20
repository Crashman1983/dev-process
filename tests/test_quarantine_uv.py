"""The quarantine's `uv run python -m pytest` form (`checks.quarantine_uv`).

Armed, a branch-push step `uv run [--frozen|--locked] python -m pytest …` counts as one
direct pytest invocation for the quarantine. A check without a subprocess shows that uv
starts the project environment's own interpreter, and the session's recorded interpreter
confirms it after the run. Anything else keeps the base ladder. Plan:
docs/analysis/2026-12-20-v139-evidence.md (U1, AC-1 to AC-4).

Every [R] case starts with the arm step (the config with both flags), so on the base the
ConfigError fails it, not an import or attribute error.
"""
import importlib
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"
UV_ARMED = {"checks": {"quarantine": True, "quarantine_uv": True}}
ELF = b"\x7fELF" + b"\0" * 60


def _mod(name):
    sys.path.insert(0, str(PROC))
    return importlib.import_module(name)


def _arm():
    """The arm step: the base refuses the unknown key."""
    tc = _mod("testing_config")
    return tc.parse(UV_ARMED)


# --- AC-1 -----------------------------------------------------------------------------------

def test_quarantine_uv_needs_quarantine():
    """AC-1 [R]: armed alone it is a ConfigError naming the key; false parses like absent."""
    tc = _mod("testing_config")
    base = tc.parse({})
    assert tc.parse({"checks": {"quarantine": True}})["checks"] == {"quarantine": True}  # the base control
    assert _arm()["checks"] == {"quarantine": True, "quarantine_uv": True}
    with pytest.raises(tc.ConfigError, match="checks.quarantine_uv"):
        tc.parse({"checks": {"quarantine_uv": True}})
    with pytest.raises(tc.ConfigError, match="checks.quarantine_uv"):
        tc.parse({"checks": {"quarantine": False, "quarantine_uv": True}})
    assert tc.parse({"checks": {"quarantine_uv": False}}) == base
    assert tc.parse({"checks": {"quarantine": True, "quarantine_uv": False}}) == tc.parse({"checks": {"quarantine": True}})
    with pytest.raises(tc.ConfigError):
        tc.parse({"checks": {"quarantine": True, "quarantine_uv": "yes"}})
    receipts = _mod("receipts")
    assert receipts.flags(_arm())["quarantine_uv"] is True
    assert receipts.flags(base)["quarantine_uv"] is False


# --- AC-2 -----------------------------------------------------------------------------------

def _tree(tmp_path: Path, *, venv=True):
    """A repository root with a project, its `.venv/bin/python` (an ELF-headed file, never
    executed) and an ELF-headed `uv` on an absolute PATH entry."""
    root = tmp_path / "repo"
    (root / ".git").mkdir(parents=True)
    (root / "pyproject.toml").write_text("[project]\nname = 'p'\nversion = '0'\n")
    if venv:
        bin_ = root / ".venv/bin"
        bin_.mkdir(parents=True)
        (bin_ / "python").write_bytes(ELF)
        (bin_ / "python").chmod(0o755)
        os.symlink("python", bin_ / "python3")
    tools = tmp_path / "tools"
    tools.mkdir()
    (tools / "uv").write_bytes(ELF)
    (tools / "uv").chmod(0o755)
    env = {"PATH": str(tools), "UV": str(tools / "uv"), "UV_RUN_RECURSION_DEPTH": "1"}
    return root, env


ARGV = ["uv", "run", "python", "-m", "pytest", "-q", "tests"]


def test_uv_launcher_refusals_and_accepted_forms(tmp_path):
    """AC-2 [R]: each refusal names its reason; the accepted forms pass."""
    _arm()
    flakes = _mod("flakes")
    root, env = _tree(tmp_path)

    def why(argv=ARGV, env=env, cwd=root):
        if flakes.uv_pytest(argv) is None:
            return "no uv form"
        return flakes.uv_launcher_problem(argv, env, cwd, root=root)

    # the accepted forms
    for argv in (ARGV, ["uv", "run", "--frozen", *ARGV[2:]], ["uv", "run", "--locked", *ARGV[2:]],
                 [str(tmp_path / "tools/uv"), *ARGV[1:]]):
        assert why(argv) is None, argv
    assert flakes.uv_pytest(["uv", "run", "--frozen", "python3", "-m", "pytest", "x"]) == ["python3", "-m", "pytest", "x"]
    assert why(env={**env, "UV_CACHE_DIR": "/c", "UV_NO_PROGRESS": "1", "UV_FROZEN": "1", "UV_LOCKED": "1",
                    "VIRTUAL_ENV": str(root / ".venv")}) is None
    # not the form: the entry-point form, --no-sync, any other option, `--`, two sync flags
    for argv in (["uv", "run", "pytest", "-q"], ["uv", "run", "--no-sync", *ARGV[2:]],
                 ["uv", "run", "--", *ARGV[2:]], ["uv", "run", "--frozen", "--locked", *ARGV[2:]],
                 ["uvx", "run", *ARGV[2:]], ["uv", "tool", "run", *ARGV[2:]], ["uv", "run", "./python", "-m", "pytest"],
                 ["uv", "run", "python", "-m", "pytest_x"], ["uv", "run", "python", "-c", "pytest"], ["uv", "run"]):
        assert flakes.uv_pytest(argv) is None, argv
    for opt in ("--with", "--with-editable", "--with-requirements", "--isolated", "--no-project", "--active",
                "-p", "--python", "--project", "--directory", "--env-file"):
        assert flakes.uv_pytest(["uv", "run", opt, *ARGV[2:]]) is None, opt
        assert flakes.uv_pytest(["uv", "run", "--frozen", opt, *ARGV[2:]]) is None, opt
    # the variables
    for name in ("UV_PROJECT_ENVIRONMENT", "UV_PYTHON", "UV_NO_SYNC"):
        assert why(env={**env, name: "x"}) == f"{name} is set — uv may run another environment", name
    assert why(env={**env, "VIRTUAL_ENV": str(tmp_path / "other")}) == \
        "VIRTUAL_ENV names another environment than the project's .venv"
    assert why(env={**env, "VIRTUAL_ENV": ".venv"}) == "VIRTUAL_ENV is relative — its environment is not certain"
    assert why(env={**env, "VIRTUAL_ENV": "../repo/.venv"}) == "VIRTUAL_ENV is relative — its environment is not certain"
    assert why(env={**env, "PYTHONPATH": "/x"}) == "PYTHONPATH is set — pytest's own modules are not certain"
    # uv itself
    (tmp_path / "tools/uv").write_text("#!/bin/sh\nexec real-uv \"$@\"\n")
    assert why() == "the launcher uv is no uv binary"
    (tmp_path / "tools/uv").write_bytes(ELF)
    assert why(env={**env, "PATH": "tools"}) == "the launcher uv is looked up through a relative PATH entry"
    assert why(env={**env, "PATH": str(tmp_path / "nowhere")}) == "the launcher uv cannot be found"
    # the project
    (root / "pyproject.toml").unlink()
    assert why() == f"no pyproject.toml in {root} — uv's project is not certain"
    (root / "pyproject.toml").write_text("")
    sub = root / "sub"
    shutil.copytree(root / ".venv", sub / ".venv", symlinks=True)
    (sub / "pyproject.toml").write_text("")
    assert why(cwd=sub) == f"a pyproject.toml in {root} may make {sub} a workspace member"
    (root / "pyproject.toml").rename(root / "pyproject.off")
    assert why(cwd=sub) is None  # no ancestor project up to the repository root
    (root / "pyproject.off").rename(root / "pyproject.toml")
    assert why(cwd=tmp_path) == f"{tmp_path} is outside the repository"
    # the launcher uv will start
    py = root / ".venv/bin/python"
    py.chmod(0o644)
    assert why() == f"the project interpreter {py} is not executable"
    py.write_text("#!/bin/sh\n")
    py.chmod(0o755)
    assert why() == f"the project interpreter {py} is no interpreter binary"
    py.unlink()
    assert why() == f"the project interpreter {py} does not exist"
    py.write_bytes(ELF)
    py.chmod(0o755)
    (root / "pytest.py").write_text("")
    assert why() == f"a pytest module in {root} would shadow pytest"
    (root / "pytest.py").unlink()
    shutil.rmtree(root / ".venv")
    assert why() == f"the project interpreter {py} does not exist"


def test_uv_form_is_posix_only(tmp_path, monkeypatch):
    """AC-2 [R]: on Windows the form is refused."""
    _arm()
    flakes = _mod("flakes")
    root, env = _tree(tmp_path)
    monkeypatch.setattr(flakes.os, "name", "nt")
    assert flakes.uv_launcher_problem(ARGV, env, root, root=root) == "the uv form is POSIX only"


def test_both_interpreter_key_forms_are_read(tmp_path):
    """AC-2 [R]: the observed launcher. The plain key (a local run) and the clone key
    (a run clone) each pass in the project environment; any other place or name refuses."""
    _arm()
    flakes = _mod("flakes")
    root, _env = _tree(tmp_path)
    bin_ = root / ".venv/bin"
    outside = tmp_path / "elsewhere/bin"
    outside.mkdir(parents=True)
    (outside / "python").write_bytes(ELF)
    (bin_ / "pythonx").write_bytes(ELF)  # another file in the folder: resolves elsewhere
    os.symlink(outside / "python", bin_ / "python3.99")

    def key(exe):
        return {"key": [str(root), ["tests"], str(root), exe]}

    def why(exe, argv=ARGV, cwd=root):
        return flakes.uv_session_problem(key(exe), argv, cwd, root=root)
    bad = "the session ran outside the project environment"
    assert why(str(bin_ / "python")) is None
    assert why(str(bin_ / "python3")) is None  # uv starts `python3` for `python`: the same file
    assert why(["clone", "", ".venv/bin/python"]) is None
    assert why(["clone", "", ".venv/bin/python3"]) is None
    link = tmp_path / "link"
    os.symlink(root, link)
    assert why(str(link / ".venv/bin/python")) is None  # the folder is resolved
    for exe in (str(outside / "python"), str(bin_ / "pythonx"), str(bin_ / "python3.99"), "python",
                ".venv/bin/python", ["clone", "", "elsewhere/bin/python"], ["clone", "x", ".venv/bin/python"],
                ["clone", "", ".venv/bin/python3.99"], None, 7, ["clone", ""]):
        assert why(exe) == bad, exe
    assert flakes.uv_session_problem({"key": None}, ARGV, root, root=root) == bad
    assert flakes.uv_session_problem({}, ARGV, root, root=root) == bad


def test_direct_pytest_is_unchanged():
    """AC-3 [P]: the base predicate for every base case."""
    flakes = _mod("flakes")
    for argv, want in ((["pytest", "-q"], True), (["/x/pytest"], True), (["python", "-m", "pytest"], True),
                       (["python3.12", "-m", "pytest", "x"], True), (["uv", "run", "python", "-m", "pytest"], False),
                       (["uv", "run", "pytest"], False), (["make", "test"], False), ([], False),
                       (["python", "-m", "pytest_x"], False)):
        assert flakes.direct_pytest(argv) is want, argv


def test_the_uv_form_is_only_tried_when_the_context_says_uv(tmp_path):
    """AC-3 [P]: without `uv` in the quarantine context a uv step gets the base line."""
    flakes = _mod("flakes")
    root, env = _tree(tmp_path)
    first = flakes.Ran(rc=1, start=0.0, text="", cause=None, abort=())
    kw = dict(first=first, folder=tmp_path / "heal", attempt="a", unit=("stack", "app"),
              red_ids=[{"stack": "app", "narrow": True}], host_lanes=(), before_tree=None, complete=True,
              repeated=False, env=env, workers=None, memory_repeat=False, timeout=None, cwd=root, out=print)
    got = flakes._quarantine_attempt(root, ARGV, quarantine={"entries": []}, **kw)
    assert got == ((), (), "the step is no direct pytest invocation (pytest, python -m pytest)")
    got = flakes._quarantine_attempt(root, ["uv", "run", "pytest"], quarantine={"entries": [], "uv": True}, **kw)
    assert got == ((), (), "the step is no direct pytest invocation (pytest, python -m pytest)")


# --- AC-3 and AC-4: a real branch push --------------------------------------------------------

UV = shutil.which("uv")
needs_uv = pytest.mark.skipif(UV is None, reason="no uv on PATH")
_UV_KEEP = {"UV", "UV_RUN_RECURSION_DEPTH", "UV_CACHE_DIR", "UV_NO_PROGRESS"}


def _uv_project(render, tmp_path, monkeypatch):
    """The quarantine fixture with a `uv run python -m pytest` stack in a uv project whose
    own `.venv` sees this session's pytest (a `.pth` line; no network)."""
    from test_pre_push import _write
    from test_receipt_i4 import Q_STACK, _q_project
    for name in list(os.environ):  # the outer `uv run` and CI must not redirect the hook's uv
        if (name.startswith("UV_") and name not in _UV_KEEP) or name == "VIRTUAL_ENV":
            monkeypatch.delenv(name)
    monkeypatch.setenv("PATH", os.pathsep.join([str(Path(UV).parent), *[
        p for p in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(p)]]))
    stack = {**Q_STACK, "runner": ["uv", "run", "python", "-m", *Q_STACK["runner"][2:]]}
    lock = tmp_path / "lockdir"
    lock.mkdir()
    pyproject = "[project]\nname = \"q\"\nversion = \"0\"\nrequires-python = \">=3.8\"\n"
    (lock / "pyproject.toml").write_text(pyproject)
    subprocess.run([UV, "lock", "--offline", "-q"], cwd=lock, check=True)
    out, bare, git, state, cfg = _q_project(render, tmp_path, stacks={"app": stack}, main_files={
        "pyproject.toml": pyproject, "uv.lock": (lock / "uv.lock").read_text()})
    gi = (out / ".gitignore").read_text() if (out / ".gitignore").exists() else ""
    if ".venv" not in gi.split():
        _write(out, ".gitignore", gi + "\n.venv/\n")
        git("add", "-A")
        git("commit", "-qm", "ignore the venv")
    base = getattr(sys, "_base_executable", None) or sys.executable
    subprocess.run([base, "-m", "venv", "--without-pip", str(out / ".venv")], check=True)
    site = next((out / ".venv/lib").glob("python*/site-packages"))
    (site / "outer.pth").write_text(str(Path(pytest.__file__).resolve().parents[1]) + "\n")
    return out, git, cfg


def _uv_push(render, tmp_path, monkeypatch):
    from test_receipt_i4 import _q_config, _q_entry, _q_ledger, _q_probe, _q_push, _q_store, _q_stores
    out, git, cfg = _uv_project(render, tmp_path, monkeypatch)
    _q_store(out, [_q_entry()])
    return out, git, cfg, _q_config, _q_ledger, _q_probe, _q_push, _q_stores


@needs_uv
def test_uv_form_off_keeps_the_ladder(render, tmp_path, monkeypatch):
    """AC-3 [P]: `checks.quarantine` armed, `quarantine_uv` off: the base line, the base
    ladder, red; nothing suppressed or stored."""
    from test_receipt_i4 import Q_ARMED
    out, git, cfg, q_config, q_ledger, q_probe, q_push, q_stores = _uv_push(render, tmp_path, monkeypatch)
    q_config(out, git, cfg, Q_ARMED, "arm the quarantine only")
    before = q_stores(out)
    r, said = q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 1 and "t suite" in q_probe(tmp_path), said
    assert "flakes: the quarantine suppresses nothing — the step is no direct pytest invocation " \
           "(pytest, python -m pytest)" in said, said
    assert not [e for e in q_ledger(out) if e.get("event") in ("suppressed", "quarantine-replay")], q_ledger(out)
    assert q_stores(out) == before


@needs_uv
def test_a_uv_step_red_only_from_quarantine_pushes_and_leaves_nothing_reusable(render, tmp_path, monkeypatch):
    """AC-4 [R]: a real local branch push with a `uv run python -m pytest` step; the red is
    only the valid entry's untouched id, whose clean replay is green. It pushes, prints the
    id, stores nothing reusable and adds one `suppressed` event. uv returns the session's
    exit (1 on the first attempt, 0 on the replay: U-A1). A `.venv/bin/python` without the
    executable bit then takes the ladder."""
    from test_receipt_i4 import Q_ARMED, Q_ID
    out, git, cfg, q_config, q_ledger, q_probe, q_push, q_stores = _uv_push(render, tmp_path, monkeypatch)
    q_config(out, git, cfg, UV_ARMED, "arm")  # on the base: a ConfigError
    q_config(out, git, cfg, Q_ARMED, "the base control")
    before = q_stores(out)
    r, said = q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 1 and "t suite" in q_probe(tmp_path), said
    assert q_stores(out) == before and not q_ledger(out), said
    q_config(out, git, cfg, UV_ARMED, "arm")
    r, said = q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 0, said
    assert f"pre-push: no stamp — red only from quarantined tests: {Q_ID}" in said, said
    assert q_probe(tmp_path).count("t suite") == 2, said  # the first run and the replay
    assert q_stores(out) == before, set(q_stores(out)) - set(before)
    events = q_ledger(out)
    assert [(e["event"], e.get("id")) for e in events] == [("quarantine-replay", None), ("suppressed", Q_ID)], events
    assert events[0]["outcome"] == "clean", events
    # the non-executable interpreter: uv still runs (it starts `python3`), the check refuses
    py = out / ".venv/bin/python"
    target = os.path.realpath(py)
    py.unlink()
    py.write_bytes(Path(target).read_bytes()[:64])
    py.chmod(0o644)
    r, said = q_push(git, tmp_path, "origin", "HEAD:refs/heads/feature-again")
    assert r.returncode == 1, said
    assert f"flakes: the quarantine suppresses nothing — the project interpreter {py} is not executable" in said, said
    assert [e["event"] for e in q_ledger(out)].count("suppressed") == 1


# --- code review round 1: the pre-run state (a fake `uv`: a link to the base interpreter, a
# real binary, that runs the committed `run` script; no network, no real uv needed) --------

_FAKE_RUN = """import os, subprocess, sys
from pathlib import Path
here = Path.cwd()
venv = here / ".venv"
if not venv.exists():  # what a first sync would do: create the environment
    subprocess.run([{base!r}, "-m", "venv", "--without-pip", str(venv)], check=True)
    site = next((venv / "lib").glob("python*/site-packages"))
    (site / "outer.pth").write_text({site!r} + "\\n")
mark = Path(os.environ["HEAL_STATE"]) / "RELOCK"
if mark.exists():  # what a relock would do: rewrite uv.lock
    mark.unlink()
    with open(here / "uv.lock", "a") as fh:
        fh.write("# relocked\\n")
py = str(venv / "bin" / sys.argv[1])
os.execv(py, [py, *sys.argv[2:]])
"""


def _fake_uv_push(render, tmp_path, monkeypatch, *, venv: bool):
    from test_pre_push import _write
    from test_receipt_i4 import (Q_STACK, _q_config, _q_entry, _q_ledger, _q_probe, _q_project, _q_push,
                                 _q_store, _q_stores)
    for name in list(os.environ):
        if (name.startswith("UV_") and name not in _UV_KEEP) or name == "VIRTUAL_ENV":
            monkeypatch.delenv(name)
    base = os.path.realpath(getattr(sys, "_base_executable", None) or sys.executable)
    tools = tmp_path / "tools"
    tools.mkdir()
    os.symlink(base, tools / "uv")
    monkeypatch.setenv("PATH", os.pathsep.join([str(tools), *[
        p for p in os.environ.get("PATH", "").split(os.pathsep) if os.path.isabs(p)]]))
    site = str(Path(pytest.__file__).resolve().parents[1])
    stack = {**Q_STACK, "runner": ["uv", "run", "python", "-m", *Q_STACK["runner"][2:]]}
    out, _bare, git, state, cfg = _q_project(render, tmp_path, stacks={"app": stack}, main_files={
        "pyproject.toml": "[project]\nname = \"q\"\nversion = \"0\"\n",
        "run": _FAKE_RUN.format(base=base, site=site)})
    gi = (out / ".gitignore").read_text() if (out / ".gitignore").exists() else ""
    _write(out, ".gitignore", gi + "\n.venv/\nuv.lock\n")
    git("add", "-A")
    git("commit", "-qm", "ignore the venv and the lock")
    (out / "uv.lock").write_text("version = 1\n")
    if venv:
        subprocess.run([base, "-m", "venv", "--without-pip", str(out / ".venv")], check=True)
        sp = next((out / ".venv/lib").glob("python*/site-packages"))
        (sp / "outer.pth").write_text(site + "\n")
    _q_store(out, [_q_entry()])
    q_config = _q_config
    q_config(out, git, cfg, UV_ARMED, "arm")
    return out, git, state, _q_ledger, _q_probe, _q_push, _q_stores


def test_the_fake_uv_control_suppresses(render, tmp_path, monkeypatch):
    """The control for the two cases below: the same fake uv with a prepared `.venv` and an
    untouched lock suppresses, so their refusals come from the change alone."""
    from test_receipt_i4 import Q_ID
    out, git, _state, q_ledger, _q_probe, q_push, _q_stores = _fake_uv_push(render, tmp_path, monkeypatch,
                                                                            venv=True)
    r, said = q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 0 and f"red only from quarantined tests: {Q_ID}" in said, said


def test_a_venv_created_by_the_run_takes_the_ladder(render, tmp_path, monkeypatch):
    """Review r1 #1 [R]: no `.venv` before the run; the first run creates it (as a sync
    would) and its session runs there. The pre-run check refuses: red, nothing suppressed."""
    out, git, _state, q_ledger, _q_probe, q_push, q_stores = _fake_uv_push(render, tmp_path, monkeypatch,
                                                                           venv=False)
    before = q_stores(out)
    r, said = q_push(git, tmp_path, "origin", "feature")
    assert (out / ".venv/bin/python").exists(), said  # the run made it
    assert r.returncode == 1, said
    assert "flakes: the quarantine suppresses nothing — the project interpreter " \
           f"{out / '.venv/bin/python'} does not exist" in said, said
    assert not [e for e in q_ledger(out) if e.get("event") == "suppressed"]
    assert q_stores(out) == before


def test_a_relock_of_an_ignored_lock_takes_the_ladder(render, tmp_path, monkeypatch):
    """Review r1 #4 [R]: the first run rewrites the git-ignored `uv.lock` (a relock the
    tree check cannot see). Red, nothing suppressed."""
    out, git, state, q_ledger, _q_probe, q_push, q_stores = _fake_uv_push(render, tmp_path, monkeypatch,
                                                                          venv=True)
    (state / "RELOCK").write_text("x")
    before = q_stores(out)
    r, said = q_push(git, tmp_path, "origin", "feature")
    assert not (state / "RELOCK").exists(), said
    assert r.returncode == 1, said
    assert "flakes: the quarantine suppresses nothing — uv.lock or the project environment changed " \
           "during the run" in said, said
    assert not [e for e in q_ledger(out) if e.get("event") == "suppressed"]
    assert q_stores(out) == before


def test_a_nonregular_lock_keeps_the_ladder_bounded(tmp_path):
    """Code review r2: a FIFO (or a link) at `uv.lock` is never read; the fingerprint is
    None, so the step takes the ladder instead of blocking the hook."""
    _arm()
    flakes = _mod("flakes")
    root, _env = _tree(tmp_path)
    assert flakes.uv_state(ARGV, root, root=root) is not None
    os.mkfifo(root / "uv.lock")
    assert flakes.uv_state(ARGV, root, root=root) is None
    (root / "uv.lock").unlink()
    (tmp_path / "real.lock").write_text("x")
    os.symlink(tmp_path / "real.lock", root / "uv.lock")
    assert flakes.uv_state(ARGV, root, root=root) is None


def test_a_fifo_launcher_on_path_is_refused_without_blocking(tmp_path):
    """Code review r3: an executable FIFO named `uv` on PATH is not a binary; the check
    returns at once and the step takes the ladder."""
    _arm()
    flakes = _mod("flakes")
    root, env = _tree(tmp_path)
    tools = Path(env["PATH"])
    (tools / "uv").unlink()
    os.mkfifo(tools / "uv")
    (tools / "uv").chmod(0o755)
    assert flakes._is_binary(tools / "uv") is False
