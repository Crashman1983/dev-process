"""certificate.py (#206): evidence paid once, only for a tree it describes."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"


def _cert():
    before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(PROC))
    try:
        spec = importlib.util.spec_from_file_location("certificate_t", PROC / "certificate.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(PROC))
        sys.dont_write_bytecode = before
    return mod


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    (root / "a.py").write_text("a = 1\n")
    (root / ".gitignore").write_text("build/\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root


def _write(c, root, kind="push", evidence="pytest -q", **kw):
    return c.write(root, kind, evidence, before_tree=c.evidence_tree(root), writer="test", **kw)


def test_a_green_run_on_a_clean_tree_is_found_with_its_record(repo, capsys):
    c = _cert()
    ok, _path = _write(c, repo)
    assert ok
    rec = c.find(repo, ("push",), {"push": "pytest -q"})
    assert rec and rec["kind"] == "push" and rec["writer"] == "test"
    assert "push certificate of tree" in c.describe(rec)
    assert c.find(repo, ("push",), {"push": "pytest -q -x"}) is None  # another command: no evidence


def test_a_bookkeeping_commit_keeps_the_certificate(repo):
    c = _cert()
    assert _write(c, repo)[0]
    (repo / ".process-work/journal").mkdir(parents=True)
    (repo / ".process-work/journal/d.md").write_text("REVIEW …\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "attest")
    assert c.find(repo, ("push",), {"push": "pytest -q"})
    (repo / "a.py").write_text("a = 2\n")
    _git(repo, "commit", "-qam", "code")
    assert c.find(repo, ("push",), {"push": "pytest -q"}) is None


@pytest.mark.parametrize("dirt", ["tracked", "untracked", "changed-tree", "makeflags", "listed-env"])
def test_no_certificate_for_a_run_that_proves_nothing(repo, monkeypatch, dirt):
    """Downstream #2474: an untracked conftest or a MAKEFLAGS override changed what ran."""
    c = _cert()
    before = c.evidence_tree(repo)
    if dirt == "tracked":
        (repo / "a.py").write_text("a = 3\n")
    elif dirt == "untracked":
        (repo / "conftest.py").write_text("import pytest\n")
    elif dirt == "changed-tree":
        (repo / "a.py").write_text("a = 4\n")
        _git(repo, "commit", "-qam", "during the run")
    elif dirt == "makeflags":
        monkeypatch.setenv("MAKEFLAGS", "-j4 MERGE_SUITE_STEPS=")
    else:
        monkeypatch.setenv("PYTEST_ADDOPTS", "-k nothing")
    ok, why = c.write(repo, "push", "pytest -q", before_tree=before, writer="t", env_names=["PYTEST_ADDOPTS"])
    assert not ok and why, why
    assert c.find(repo, ("push",), {"push": "pytest -q"}) is None


@pytest.mark.parametrize("flags,named", [
    ("is", "-i"), ("ki -j4", "-i"), ("s -- PIN=x", "assignment"), ("-n", "-n"), ("-wt", "-t"),
    ("--eval=override\\ PIN:=evil", "--eval"), ("-E override\\ PIN:=evil", "-E"),
    ("-o stale.o", "-o"), ("--assume-old=x", "--assume-old"),
    ("e", "-e"), ("--ignore-err", "--ignore-err"), ("--keep-go", "--keep-go"), ("--env", "--env"),
    ("--dry", "--dry"), ("--tou", "--tou"),
])
def test_makeflags_that_change_what_ran_certify_nothing(repo, monkeypatch, flags, named):
    """Downstream #2149: `make -i` (MAKEFLAGS=is) or `--eval` certified a run the suite never did."""
    c = _cert()
    monkeypatch.setenv("MAKEFLAGS", flags)
    ok, why = _write(c, repo)
    assert not ok and named in why, why


@pytest.mark.parametrize("flags", ["s", "w -j4 --no-print-directory", "-j4", "-Otarget", "--jobs=4",
                                   "-l2 -j4", "-C sub", " -j4 --jobserver-auth=fifo:/tmp/x",
                                   "--output-sync=target", "k", "k -j4 --no-print-directory",
                                   "-k", "--keep-going"])
def test_makeflags_that_only_shape_the_run_still_certify(repo, monkeypatch, flags):
    c = _cert()
    monkeypatch.setenv("MAKEFLAGS", flags)
    assert _write(c, repo)[0], flags


def test_ignored_files_and_makeflags_without_assignment_do_not_block(repo, monkeypatch):
    c = _cert()
    (repo / "build").mkdir()
    (repo / "build/out.txt").write_text("x")
    monkeypatch.setenv("MAKEFLAGS", "-j4 --no-print-directory")
    assert _write(c, repo)[0]


def test_a_failing_git_status_writes_nothing(repo, monkeypatch):
    c = _cert()
    before = c.evidence_tree(repo)
    real = c._git
    monkeypatch.setattr(c, "_git", lambda root, *a, **kw: subprocess.CompletedProcess(a, 128, b"", b"boom")
                        if a[:1] == ("status",) else real(root, *a, **kw))
    ok, why = c.write(repo, "push", "pytest -q", before_tree=before, writer="t")
    assert not ok and "git status failed" in why


def test_the_store_keeps_the_newest(repo, monkeypatch):
    c = _cert()
    monkeypatch.setattr(c, "KEPT", 3)
    for i in range(5):
        assert _write(c, repo, evidence=f"cmd {i}")[0]
        os.utime(c._store(repo, "push") / f"{c.evidence_tree(repo)}-{c.evidence_hash(f'cmd {i}')}", (i, i))
    _write(c, repo, evidence="cmd 5")
    assert len([p for p in c._store(repo, "push").iterdir() if not p.name.startswith(".")]) == 3


def test_a_merge_certificate_serves_a_branch_push(repo):
    c = _cert()
    assert _write(c, repo, kind="merge", evidence="make test-merge")[0]
    rec = c.find(repo, ("push", "merge"), {"push": "stacks", "merge": "make test-merge"})
    assert rec and rec["kind"] == "merge"
    assert c.find(repo, ("merge",), {"merge": "make other"}) is None


def test_p33_evidence_tree_matches_legacy_across_entry_types_and_empty_commit(tmp_path):
    """P3.3: 1-subprocess `evidence_tree()` produces bit-identical git tree OIDs to the
    legacy 3-subprocess index implementation for normal files, subdirectories (`040000`),
    executables (`100755`), symlinks (`120000`), `.process-work/` exclusion, and empty commits."""
    c = _cert()
    r = tmp_path / "tree_repo"
    r.mkdir()
    for cmd in (["init", "-q", "-b", "main"], ["config", "user.email", "t@t"],
                ["config", "user.name", "t"], ["commit", "-q", "--allow-empty", "-m", "empty"]):
        subprocess.run(["git", *cmd], cwd=r, check=True, capture_output=True)
    # Empty commit
    assert c.evidence_tree(r) == c._evidence_tree_legacy(r)
    # Mix of files, nested subdir (mode 040000), executable, symlink, and .process-work/
    (r / "sub").mkdir()
    (r / "sub/mod.py").write_text("x = 1\n", encoding="utf-8")
    exe = r / "run.sh"
    exe.write_text("#!/bin/sh\necho hi\n", encoding="utf-8")
    exe.chmod(0o755)
    try:
        (r / "link.txt").symlink_to("sub/mod.py")
    except OSError:
        pass
    (r / ".process-work/journal").mkdir(parents=True)
    (r / ".process-work/journal/2026-11-29.md").write_text("note\n", encoding="utf-8")
    subprocess.run(["git", "add", "-A"], cwd=r, check=True, capture_output=True)
    subprocess.run(["git", "commit", "-qm", "mixed"], cwd=r, check=True, capture_output=True)
    oid = c.evidence_tree(r)
    assert oid is not None and oid == c._evidence_tree_legacy(r)
    # Editing only .process-work/ keeps the exact same evidence_tree OID
    (r / ".process-work/journal/2026-11-29.md").write_text("updated\n", encoding="utf-8")
    subprocess.run(["git", "commit", "-qam", "docs: journal"], cwd=r, check=True, capture_output=True)
    assert c.evidence_tree(r) == oid



# --- v2.117 (#490): retried certificates, their first-run log, the lane suffix ----------

def test_retried_and_first_log_are_record_fields_not_evidence(repo):
    c = _cert()
    log, err = c.store_log(repo, "a1", "first run output\n")
    assert log and err is None
    ok, _ = _write(c, repo, kind="merge", evidence="make test-merge", retried=["t.py::test_x"], first_log=log)
    assert ok
    rec = c.find(repo, ("merge",), {"merge": "make test-merge"})  # the same evidence string finds it
    assert rec["retried"] == ["t.py::test_x"] and rec["first_log"] == log
    text = c.describe(rec)
    assert "retried: t.py::test_x" in text and log in text


def test_certificate_records_and_describes_reason_load(repo):
    """v2.119 T (#501): a green after a quiet re-run never reads as a plain green."""
    c = _cert()
    load = {"peak": 1.6, "mean": 1.2, "cpus": 8}
    ok, _ = _write(c, repo, kind="merge", evidence="make test-merge", retried=["suite"], reason="load", load=load)
    assert ok
    rec = c.find(repo, ("merge",), {"merge": "make test-merge"})
    assert rec["reason"] == "load" and rec["load"] == load
    assert "retried (load: peak 1.6/CPU, mean 1.2/CPU): suite" in c.describe(rec), c.describe(rec)
    ok, _ = _write(c, repo, kind="merge", evidence="make test-merge", retried=["stage:unit"], reason="load")
    rec = c.find(repo, ("merge",), {"merge": "make test-merge"})
    assert "retried (load): stage:unit" in c.describe(rec), c.describe(rec)


def test_certificate_refuses_a_load_reason_without_retried(repo):
    c = _cert()
    ok, why = _write(c, repo, kind="merge", evidence="make test-merge", retried=[], reason="load",
                     load={"peak": 1.6, "mean": 1.2, "cpus": 8})
    assert not ok and why == "a load reason needs the retried ids or stages"
    assert c.find(repo, ("merge",), {"merge": "make test-merge"}) is None


def test_an_old_record_without_the_new_fields_is_still_found_and_described(repo):
    c = _cert()
    assert _write(c, repo)[0]
    rec = c.find(repo, ("push",), {"push": "pytest -q"})
    assert "retried" not in c.describe(rec)


def test_a_log_that_cannot_be_written_still_certifies_and_says_so(repo, monkeypatch):
    c = _cert()
    monkeypatch.setattr(c, "_logs_dir", lambda root: None)
    log, err = c.store_log(repo, "a1", "x")
    assert log is None and err
    ok, _ = _write(c, repo, retried=["t::x"], first_log=None, first_log_error=err)
    assert ok
    rec = c.find(repo, ("push",), {"push": "pytest -q"})
    assert rec["first_log"] is None and "first run log unavailable" in c.describe(rec)


def test_store_log_keeps_the_tail_and_one_file_per_attempt(repo, monkeypatch):
    c = _cert()
    monkeypatch.setattr(c, "LOG_BYTES", 10)
    a, _ = c.store_log(repo, "a1", "0123456789abcdef")
    b, _ = c.store_log(repo, "a2", "x")
    assert a != b and Path(a).read_text() == "6789abcdef"


def test_the_sweep_keeps_referenced_logs_and_removes_orphans(repo, monkeypatch):
    c = _cert()
    monkeypatch.setattr(c, "KEPT", 1)
    old, _ = c.store_log(repo, "old", "x")
    assert _write(c, repo, evidence="cmd 0", retried=["t"], first_log=old)[0]
    os.utime(c._store(repo, "push") / f"{c.evidence_tree(repo)}-{c.evidence_hash('cmd 0')}", (1, 1))
    new, _ = c.store_log(repo, "new", "y")
    assert _write(c, repo, evidence="cmd 1", retried=["t"], first_log=new)[0]
    assert Path(new).exists() and not Path(old).exists()  # cmd 0 rotated out: its log is swept


def test_same_key_replacement_keeps_only_the_newest_log(repo):
    c = _cert()
    first, _ = c.store_log(repo, "a1", "x")
    assert _write(c, repo, retried=["t"], first_log=first)[0]
    second, _ = c.store_log(repo, "a2", "y")
    assert _write(c, repo, retried=["t"], first_log=second)[0]
    assert Path(second).exists() and not Path(first).exists()


def test_a_log_stored_before_its_certificate_survives_a_sweep_in_between(repo):
    # the sweep runs under the store lock and spares logs younger than the grace window:
    # a writer that stored its log and has not published yet keeps it
    c = _cert()
    pending, _ = c.store_log(repo, "pending", "x")
    assert _write(c, repo, evidence="other")[0]  # a write by someone else sweeps
    assert Path(pending).exists()


def test_the_same_attempt_name_twice_keeps_both_logs(repo):
    """M6: a recycled pid, or two heals in one train stamp, must not overwrite a log
    an older certificate still names."""
    c = _cert()
    a, _ = c.store_log(repo, "train-x", "first")
    b, _ = c.store_log(repo, "train-x", "second")
    assert a != b and Path(a).read_text() == "first" and Path(b).read_text() == "second"


def test_a_log_named_through_a_relative_root_survives_a_sweep_from_an_absolute_one(repo, monkeypatch):
    """M6: the reference is compared as the file, not as the path string."""
    c = _cert()
    monkeypatch.chdir(repo)
    log, _ = c.store_log(Path("."), "rel", "x")
    assert _write(c, Path("."), evidence="cmd rel", retried=["t"], first_log=log)[0]
    os.utime(log, (1, 1))  # older than the grace window: only the reference keeps it
    assert _write(c, repo, evidence="cmd abs")[0]  # an absolute-root write sweeps
    assert Path(repo / ".git/process-certificates/logs" / Path(log).name).exists()


def test_concurrent_writes_to_different_keys_keep_both_logs(repo):
    import threading
    c = _cert()
    out = {}

    def one(name):
        log, _ = c.store_log(repo, name, name)
        out[name] = (log, _write(c, repo, evidence=f"cmd {name}", retried=["t"], first_log=log)[0])
    ts = [threading.Thread(target=one, args=(n,)) for n in ("a", "b")]
    for t in ts:
        t.start()
    for t in ts:
        t.join()
    assert all(ok and Path(log).exists() for log, ok in out.values())


def _cache(c, repo, lane, **kw):
    import json as _json
    common = Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    p = common / "process-lanes/remote" / f"{lane}.json"
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(_json.dumps(kw))


def test_lane_suffix_is_empty_without_a_host_lane_and_with_here(repo, monkeypatch):
    c = _cert()
    assert c.lane_suffix(repo) == ""
    monkeypatch.setattr(c, "_remote_lanes", lambda root: {"testlane": {"host": "vm", "remote_root": "/srv"}})
    monkeypatch.setenv("PROCESS_LANE_HERE", "1")
    assert c.lane_suffix(repo) == ""


def test_lane_suffix_counts_only_an_explicit_here(repo, monkeypatch):
    """G3 in the certificate reader: only 1/true/yes mean "ran here"; any other
    non-empty value is unknown and certifies nothing (never silently local)."""
    c = _cert()
    monkeypatch.setattr(c, "_remote_lanes", lambda root: {"testlane": {"host": "vm", "remote_root": "/srv"}})
    for value in ("true", "yes"):
        monkeypatch.setenv("PROCESS_LANE_HERE", value)
        assert c.lane_suffix(repo) == "", value
    for value in ("0", "false", "no", "2"):
        monkeypatch.setenv("PROCESS_LANE_HERE", value)
        assert c.lane_suffix(repo) is None, value


def test_lane_suffix_reads_a_matching_cache_and_refuses_a_mismatch(repo, monkeypatch):
    c = _cert()
    spec = {"host": "vm", "remote_root": "/srv", "tools": ["python3 --version"]}
    monkeypatch.setattr(c, "_remote_lanes", lambda root: {"testlane": spec})
    monkeypatch.delenv("PROCESS_LANE_HERE", raising=False)
    assert c.lane_suffix(repo) is None  # no cache: unknown
    _cache(c, repo, "testlane", host="vm", remote_root="/srv", profile=c.lane_profile(spec), fp="ab12")
    assert c.lane_suffix(repo) == "\nlanes=testlane@vm:ab12"
    _cache(c, repo, "testlane", host="other", remote_root="/srv", profile=c.lane_profile(spec), fp="ab12")
    assert c.lane_suffix(repo) is None
    _cache(c, repo, "testlane", host="vm", remote_root="/srv", profile="stale", fp="ab12")
    assert c.lane_suffix(repo) is None
    for fp in (["ab12"], " ", 12):  # m3: a fingerprint is a non-blank string
        _cache(c, repo, "testlane", host="vm", remote_root="/srv", profile=c.lane_profile(spec), fp=fp)
        assert c.lane_suffix(repo) is None, fp


def test_lane_suffix_joins_the_merge_evidence(repo, monkeypatch):
    c = _cert()
    monkeypatch.setattr(c, "lane_suffix", lambda root: "\nlanes=t@vm:1")
    assert c.merge_evidence(repo, "make test", None) == "make test\nlanes=t@vm:1"
    monkeypatch.setattr(c, "lane_suffix", lambda root: None)
    assert c.merge_evidence(repo, "make test", None) is None


def test_write_refuses_when_the_lane_host_changed_and_records_hosts(repo, monkeypatch):
    c = _cert()
    monkeypatch.setattr(c, "lane_suffix", lambda root: "\nlanes=t@vm:2")
    ok, why = _write(c, repo, before_suffix="\nlanes=t@vm:1")
    assert not ok and why == "the lane host changed during the run"
    ok, why = _write(c, repo, before_suffix=None)
    assert not ok and "unknown" in why
    ok, _ = _write(c, repo, before_suffix="\nlanes=t@vm:2", hosts=["vm"])
    assert ok
    rec = c.find(repo, ("push",), {"push": "pytest -q"})
    assert rec["hosts"] == ["vm"] and c.describe(rec).endswith(" on vm")


def test_clear_run_reports_a_marker_it_could_not_remove(repo, monkeypatch):
    c = _cert()
    gitdir = Path(_git(repo, "rev-parse", "--absolute-git-dir"))
    folder = gitdir / "merge-suite"
    folder.mkdir()
    (folder / "stages").write_text("unit\n")
    (folder / "unit.time").write_text("1 2 0\n")
    (folder / "unit.retry").write_text("a 0 3\n")
    assert c.clear_run(repo) is True
    assert not any(folder.iterdir())
    (folder / "unit.time").write_text("1 2 0\n")
    real = Path.unlink

    def deny(self, *a, **kw):
        if self.name == "unit.time":
            raise PermissionError("denied")
        return real(self, *a, **kw)
    monkeypatch.setattr(Path, "unlink", deny)
    assert c.clear_run(repo) is False


def test_clear_run_removes_every_heal_folder_but_the_attempts_own(repo):
    # S3 (#490): a sidecar of another attempt never counts for this one
    c = _cert()
    folder = Path(_git(repo, "rev-parse", "--absolute-git-dir")) / "merge-suite"
    for name in ("heal-1-1", "heal-2-2"):
        (folder / name / "first").mkdir(parents=True)
        (folder / name / "first" / "0000.json").write_text("{}")
    (folder / "heal-3-3").symlink_to(folder / "heal-1-1")
    assert c.clear_run(repo, keep="heal-2-2") is True
    assert sorted(p.name for p in folder.iterdir()) == ["heal-2-2"]
    assert c.clear_run(repo) is True and not any(folder.iterdir())


def test_healed_complete_needs_every_stage_fresh_and_green(repo):
    c = _cert()
    gitdir = Path(_git(repo, "rev-parse", "--absolute-git-dir"))
    folder = gitdir / "merge-suite"
    folder.mkdir()
    (folder / "stages").write_text("a b\n")
    (folder / "a.time").write_text("1 2 0\n")
    (folder / "b.time").write_text("1 2 0\n")
    os.utime(folder / "a.time", (100, 100))
    os.utime(folder / "b.time", (300, 300))
    assert c.healed_complete(repo, since=50) is True
    assert c.healed_complete(repo, since=200) is False  # a.time is older than the attempt: not run
    (folder / "b.time").write_text("1 2 1\n")
    os.utime(folder / "b.time", (300, 300))
    assert c.healed_complete(repo, since=50) is False  # a red stage


def test_without_fcntl_logs_go_by_age_not_by_reference(repo, monkeypatch):
    import sys as _sys
    c = _cert()
    young, _ = c.store_log(repo, "young", "x")
    old, _ = c.store_log(repo, "old", "x")
    os.utime(old, (1, 1))
    monkeypatch.setitem(_sys.modules, "fcntl", None)
    assert _write(c, repo, retried=["t"], first_log=None)[0]
    assert Path(young).exists() and not Path(old).exists()


def test_an_unreadable_lane_config_is_an_unknown_host(repo):
    c = _cert()
    d = repo / "docs/process"
    d.mkdir(parents=True, exist_ok=True)
    (d / "testing.local.json").write_text("{not json")
    assert c.lane_suffix(repo) is None


def test_a_selection_certificate_is_never_a_full_one(repo):
    c = _cert()
    evidence = c.selection_evidence("pytest -q", {"app": ["tests/app"]}, {"stack": "app"})
    assert _write(c, repo, kind="merge", evidence=evidence)[0]
    assert c.find(repo, ("merge",), {"merge": evidence})
    assert c.find(repo, ("merge",), {"merge": "pytest -q"}) is None


def test_describe_names_a_selected_run():
    c = _cert()
    assert "selected tests only — not a full run" in c.describe({
        "kind": "merge", "tree": "a" * 40, "evidence": "pytest -q\nselect=abcd",
    })


def test_no_certificate_while_a_selection_is_in_the_environment(repo, monkeypatch):
    c = _cert()
    monkeypatch.setenv("PROCESS_TEST_SELECT", "")
    ok, why = _write(c, repo)
    assert not ok and "a selected run" in why


@pytest.mark.parametrize("names", ["unit lint", "unit unit lint", "unit"])
def test_full_coverage_requires_unique_declared_stages(repo, names):
    import time

    c = _cert()
    now = time.time()
    folder = repo / ".git/merge-suite"
    folder.mkdir()
    (folder / "stages").write_text(names)
    for name in set(names.split()):
        (folder / f"{name}.time").write_text(f"{now} {now} 0\n")
    assert c.healed_complete(repo, now, expected={"unit", "lint"}) == (names == "unit lint")


def _fake_python(path: Path, line: str) -> None:
    """An executable named like an interpreter that reports `line` to the env probe."""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(f"#!/bin/sh\necho '{line}'\n")
    path.chmod(0o755)


@pytest.mark.skipif(os.name == "nt", reason="a POSIX shell stands in for the interpreter")
def test_env_and_heal_policy_in_key(repo, monkeypatch):
    """v2.135 AC-14 (U6.1 `env`, review B4-r1 #2): armed binding, a certificate carries the
    `env` of the interpreter its configured test command actually runs (named by the
    command's own words), sampled before and after the run; it misses on another
    interpreter or runner version, a changed lockfile or lane executable, an old `env`
    version or `heal_policy`. A command whose interpreter cannot be told (`make …`) has no
    `env` — no bound certificate — and a `.venv` the command does not name is never used.
    Unbound (flags off) the record carries nothing and is read as before."""
    import json

    monkeypatch.syspath_prepend(str(PROC))
    import certificate
    import receipts
    py = repo / "tools/python3.99"
    _fake_python(py, "/fake/bin/python3.99 3.99.0 cpython-399 9.9.9")
    suite = "tools/python3.99 -m pytest -q"
    cfg = {"stacks": {}, "merge_suite": suite}
    (repo / "docs/process").mkdir(parents=True)
    (repo / "docs/process/testing.local.json").write_text(json.dumps(cfg))
    (repo / "uv.lock").write_text("version = 1\n")
    (repo / ".git/info/exclude").write_text(".venv/\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-q", "-m", "config, interpreter and lockfile")

    def write(env="sample"):
        att = receipts.attribution(frozenset())
        if env == "sample":
            env = receipts.env_digest(repo, suite)  # the writer's sample before its run
        if env is not None:
            att = {**att, "env": env}
        return certificate.write(repo, "merge", suite, before_tree=certificate.evidence_tree(repo), writer="t",
                                 attribution=att)

    def find():
        return certificate.find(repo, ("merge",), {"merge": suite})

    # flags off: the base — no attribution written, none required
    assert receipts.line_suffix(repo, False) == ""
    ok, why = certificate.write(repo, "merge", suite, before_tree=certificate.evidence_tree(repo), writer="t")
    assert ok, why
    assert find() is not None and "attribution" not in find()
    (repo / "docs/process/testing.local.json").write_text(json.dumps({**cfg, "checks": {"receipt_binding": True}}))
    _git(repo, "commit", "-qam", "arm")
    assert find() is None  # an unbound record misses a bound reader
    ok, why = write()
    assert ok, why
    rec = find()
    env = receipts.env_digest(repo, suite)
    assert rec is not None and env and rec["attribution"]["env"] == env
    assert rec["attribution"]["heal_policy"] == receipts.HEAL_POLICY
    evidence = receipts.env_evidence(repo, suite)
    assert "python=/fake/bin/python3.99 3.99.0 cpython-399 9.9.9" in evidence and "uv.lock@" in evidence, evidence

    # another interpreter version, another runner version: a miss
    for line in ("/fake/bin/python3.99 3.99.1 cpython-399 9.9.9", "/fake/bin/python3.99 3.99.0 cpython-399 9.9.10"):
        _fake_python(py, line)
        assert find() is None, line
    _fake_python(py, "/fake/bin/python3.99 3.99.0 cpython-399 9.9.9")
    assert find() is not None
    # sampled before and after: an environment that changed during the run writes nothing
    ok, why = write(env="0" * 16)
    assert not ok and "changed during the run" in why, why
    ok, why = write(env=None)  # no sample before the run
    assert not ok and "env" in why, why
    # another or an unknown lane executable: a miss
    with monkeypatch.context() as m:
        m.setattr(certificate, "lane_suffix", lambda root: "\nlanes=remote@host:fp-other")
        assert find() is None
    with monkeypatch.context() as m:
        m.setattr(certificate, "lane_suffix", lambda root: None)  # the lane host is unknown
        assert find() is None
        assert receipts.line_suffix(repo, True) is None  # line receipts: no read, no write
        ok, why = write()
        assert not ok and "env" in why
    # a command whose interpreter its words do not name: unknown, even beside a `.venv`
    _fake_python(repo / ".venv/bin/python", "/venv/python 3.99.0 cpython-399 9.9.9")
    (repo / ".venv/pyvenv.cfg").write_text("home = /x\nversion_info = 3.99.0\n")
    for other in ("make test-merge", "sh -c 'pytest'", "pytest -q && true"):
        assert receipts.env_digest(repo, other) is None, other
    # `uv run …` names uv's project environment — that `.venv`
    assert "python=/venv/python 3.99.0" in receipts.env_evidence(repo, "uv run pytest -q")
    assert "python=/venv/python 3.99.0" in receipts.env_evidence(repo, "uv run --frozen pytest -q")
    # review B4-r2 #2: the command that runs is the one probed — an inline assignment (its own
    # PATH), a `uv run` option that picks the interpreter, or a wrapper under uv: unknown
    for other in ("PATH=/elsewhere tools/python3.99 -m pytest", "env PATH=/x tools/python3.99 -m pytest",
                  "uv run --python 3.12 pytest", "uv run --project sub pytest", "uv run make test"):
        assert receipts.env_digest(repo, other) is None, other
    # a stack's `full` command runs too: probed itself; one that cannot be told is unknown
    stack = {"paths": ["app/"], "runner": ["tools/python3.99", "-m", "pytest", "{paths}"], "tests": ["t/test_*.py"],
             "map": [{"from": "app/*.py", "to": ["t"]}], "unmapped": "full"}
    armed = {**cfg, "checks": {"receipt_binding": True}}
    conf = repo / "docs/process/testing.local.json"
    conf.write_text(json.dumps({**armed, "stacks": {"app": {**stack, "full": ["tools/python3.99", "-m", "pytest"]}}}))
    assert receipts.env_digest(repo, "") is not None
    _fake_python(repo / "tools/python3.98", "/fake/bin/python3.98 3.98.0 cpython-398 9.9.9")
    conf.write_text(json.dumps({**armed, "stacks": {"app": {**stack, "full": ["tools/python3.98", "-m", "pytest"]}}}))
    assert "python=/fake/bin/python3.98" in receipts.env_evidence(repo, "")
    conf.write_text(json.dumps({**armed, "stacks": {"app": {**stack, "full": ["make", "test"]}}}))
    assert receipts.env_digest(repo, "") is None
    conf.write_text(json.dumps(armed))
    # a changed lockfile is another environment
    (repo / "uv.lock").write_text("version = 2\n")
    _git(repo, "commit", "-qam", "lock")
    assert receipts.env_digest(repo, suite) != env
    _git(repo, "reset", "-q", "--hard", "HEAD~1")
    assert find() is not None and receipts.env_digest(repo, suite) == env

    # an old env version, a record without env, an old heal_policy: a miss
    path = certificate._store(repo, "merge") / f"{certificate.evidence_tree(repo)}-{certificate.evidence_hash(suite)}"
    good = json.loads(path.read_text())
    for att in ({**good["attribution"], "env": "0" * 16}, {k: v for k, v in good["attribution"].items() if k != "env"},
                {**good["attribution"], "heal_policy": receipts.HEAL_POLICY - 1}):
        path.write_text(json.dumps({**good, "attribution": att}))
        assert find() is None, att
    path.write_text(json.dumps(good))
    assert find() is not None
