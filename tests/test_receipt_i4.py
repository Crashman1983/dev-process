"""v2.135 B4 — invariant I4 (receipts and touched tests) through the real entry points.

I4: no reusable green (stamp, memo, certificate, publish proof) unless every failure of
that run is positively attributed, no touched-file failure healed, and reuse sees the
same attribution inputs, including the comparison range.

Flags (`docs/process/testing.local.json`): `checks.receipt_binding` and
`train.touched_never_heal`, both off by default. Where the base breaks I4 the flags-off
case is a strict xfail: it documents the break and pins that flags off still decide as
the base does. Trees and suites are real. Plan: docs/analysis/2026-12-17-autopilot.md
(Method from round 4, U6, U7.2; AC-14, AC-15). Spike S3 wrote the first cases.
"""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"
# `receipts` is pure: appended last, so a rendered project's scripts (inserted first) still win
sys.path.append(str(PROC))

ARMED = {"checks": {"receipt_binding": True}, "train": {"touched_never_heal": True}}
BINDING_ONLY = {"checks": {"receipt_binding": True}}


def _off_breaks(why: str, armed=None):
    return [pytest.param(None, marks=pytest.mark.xfail(strict=True, reason=f"base breaks I4: {why}"), id="off"),
            pytest.param(armed or ARMED, id="armed")]


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


def _commit_repo(root: Path, files: dict[str, str]) -> Path:
    root.mkdir(parents=True)
    _git(root, "init", "-q", "-b", "main")
    for k, v in (("user.email", "t@t"), ("user.name", "t"), ("commit.gpgsign", "false")):
        _git(root, "config", k, v)
    for rel, text in files.items():
        p = root / rel
        p.parent.mkdir(parents=True, exist_ok=True)
        p.write_text(text)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    return root


# --- the configuration: three flags, off by default, unchanged parse when absent ---------

def test_the_receipt_flags_parse_only_when_set():
    import testing_config
    base = testing_config.parse({})
    assert "checks" not in base and "train" not in base
    got = testing_config.parse({"checks": {"receipt_binding": True, "reuse_gates": False},
                                "train": {"touched_never_heal": True}})
    assert got["checks"] == {"receipt_binding": True}  # a false flag parses like an absent one
    assert got["train"] == {"adaptive": False, "max_aboard": 4, "touched_never_heal": True}
    # review B4-r1 #8: the defaults written out keep the parsed form — and the push `proved` hash
    assert testing_config.parse({"checks": {"receipt_binding": False, "reuse_gates": False}}) == base
    # review B4-r3 #8: a block of only the false U7.2 flag parses exactly like no block
    assert testing_config.parse({"train": {"touched_never_heal": False}}) == base
    assert testing_config.parse({"merge_suite": "make test", "train": {"touched_never_heal": False}}) \
        == testing_config.parse({"merge_suite": "make test"})
    assert testing_config.parse({"train": {"adaptive": True, "touched_never_heal": False}}) \
        == testing_config.parse({"train": {"adaptive": True}})
    # A4's block keeps its parsed form when the new flag is absent (the push stamp's hash)
    assert testing_config.parse({"train": {"adaptive": True}})["train"] == {"adaptive": True, "max_aboard": 4}
    # v2.136 Q0: `checks.quarantine` parses like the others — only when set
    assert testing_config.parse({"checks": {"quarantine": True}})["checks"] == {"quarantine": True}
    assert testing_config.parse({"checks": {"quarantine": False}}) == base
    for bad in ({"checks": {"receipt_binding": 1}}, {"checks": {"quarantine": "yes"}}, {"checks": []},
                {"checks": {"quarantined": True}},
                {"train": {"touched_never_heal": "yes"}}, {"train": {"quarantine": True}}):
        with pytest.raises(testing_config.ConfigError):
            testing_config.parse(bad)


# --- the one predicate ---------------------------------------------------------------------

def test_the_predicate_binds_heal_policy_and_the_range_of_a_healed_run():
    import receipts
    rng = frozenset({"src/b.py"})
    env: dict = {}  # `env` is not bound in this release (rolled to the next)

    def reader(paths):
        return receipts.reader_of(paths)
    clean = {"attribution": receipts.attribution(rng)}
    healed = {"retried": ["t/test_f.py::test_x"],
              "attribution": receipts.attribution(rng, ["t/test_f.py::test_x"])}
    assert healed["attribution"]["healed"] == ["t/test_f.py::test_x"]
    assert not receipts.reusable({}, reader(rng))[0]  # no attribution: written before
    assert not receipts.reusable({"attribution": {**clean["attribution"], "heal_policy": 0}}, env)[0]
    # a first-run-clean receipt had nothing to attribute: its range is not compared
    for other in (rng, frozenset(), None):
        assert receipts.reusable(clean, reader(other))[0]
    assert receipts.reusable(clean, env)[0]
    # a healed one hits only under the same touched set
    assert receipts.reusable(healed, reader(rng))[0]
    for other in (frozenset(), rng | {"t/test_f.py"}, None):
        assert not receipts.reusable(healed, reader(other))[0], other
    assert not receipts.reusable(healed, env)[0]  # a reader without a range is bound
    # the writer refuses a reusable receipt for a touched or unknown healed id
    assert receipts.attribution(rng | {"t/test_f.py"}, ["t/test_f.py::test_x"]) is None
    assert receipts.attribution(rng, ["noid"]) is None
    assert receipts.attribution(None, ["t/test_f.py::test_x"]) is None  # range unreadable


def test_ids_resolve_against_their_session_rootdir(tmp_path):
    import receipts
    flaky = "tests_app/test_flaky.py::test_flaky"
    assert receipts.classify([flaky, "noid"], frozenset({"tests_app/test_flaky.py"})) == ([flaky], ["noid"])
    assert receipts.classify([flaky], frozenset({"src/b.py"})) == ([], [])
    assert receipts.classify([flaky], None) == ([], [flaky])  # range unreadable: unknown, not touched
    assert receipts.id_path("t.py::x", root=tmp_path, rootkey=str(tmp_path / "sub")) == "sub/t.py"
    assert receipts.id_path("t.py::x", root=tmp_path, rootkey=["clone", "", "pkg"]) == "pkg/t.py"
    assert receipts.id_path("t.py::x", root=tmp_path, rootkey=None) is None  # no rootdir: unnamed
    assert receipts.id_path("../t.py::x", root=None, rootkey=None) is None
    # review B4-r3 #5: a file-only id (a collection error) is its file, from the session root
    assert receipts.id_path("t.py", root=tmp_path, rootkey=str(tmp_path / "sub")) == "sub/t.py"
    assert receipts.id_path("tests_app/test_flaky.py") == "tests_app/test_flaky.py"
    assert receipts.classify(["tests_app/test_flaky.py"], frozenset({"tests_app/test_flaky.py"})) \
        == (["tests_app/test_flaky.py"], [])


# --- a reader that passes no range is bound (`certificate.find` reads the flag) ------------

def _certificate_store(tmp_path, flags):
    import certificate
    import receipts
    cfg = {"stacks": {}} | (flags or {})
    root = _commit_repo(tmp_path / "r", {"a.py": "a = 1\n", "docs/process/testing.local.json": json.dumps(cfg)})
    rng = frozenset({"a.py"})
    ok, why = certificate.write(root, "push", "pytest -q", before_tree=certificate.evidence_tree(root),
                                writer="test", retried=["t.py::x"],
                                attribution=receipts.attribution(rng, ["t.py::x"]))
    assert ok, why
    return certificate, root, rng


@pytest.mark.parametrize("flags", _off_breaks("a reader without a range reuses a healed certificate",
                                              BINDING_ONLY))
def test_a_reader_without_a_range_is_bound(tmp_path, flags):
    import receipts
    certificate, root, rng = _certificate_store(tmp_path, flags)
    # every caller that names no range: attest, the selection readers, an old caller
    assert certificate.find(root, ("push",), {"push": "pytest -q"}) is None
    # the reader with the receipt's own range still hits
    assert certificate.find(root, ("push",), {"push": "pytest -q"}, reader=receipts.reader_of(rng)) is not None


def test_an_unreadable_config_binds(tmp_path):
    certificate, root, _rng = _certificate_store(tmp_path, None)
    (root / "docs/process/testing.local.json").write_text("{not json")
    assert certificate.find(root, ("push",), {"push": "pytest -q"}) is None


def test_an_unreadable_config_makes_even_a_flags_off_certificate_miss(tmp_path):
    """Accepted fail-closed (release note): a testing.local.json that exists but cannot be
    read might arm the binding, so every certificate lookup misses — even a plain one
    written with the flags off — until it parses. The cost is one suite run, never a green."""
    import certificate
    root = _commit_repo(tmp_path / "r", {"a.py": "a = 1\n",
                                         "docs/process/testing.local.json": json.dumps({"stacks": {}})})
    ok, why = certificate.write(root, "push", "pytest -q", before_tree=certificate.evidence_tree(root), writer="t")
    assert ok, why
    assert certificate.find(root, ("push",), {"push": "pytest -q"}) is not None  # flags off: the base
    (root / "docs/process/testing.local.json").write_text("{not json")
    assert certificate.find(root, ("push",), {"push": "pytest -q"}) is None


# --- the healed signal of `test_select.run` (U6.1; the slice B3 reads) ---------------------

def _select_repo(tmp_path, monkeypatch):
    from test_test_select import BACKEND, _flaky_stack, _sel_module
    files = {rel: "x = 1\n" for rel in ("backend/src/app/api/util.py", "backend/tests/api/test_api.py")}
    files["docs/process/testing.local.json"] = json.dumps({"stacks": {"backend": BACKEND}})
    root = _commit_repo(tmp_path / "r", files)
    _git(root, "checkout", "-q", "-b", "feature")
    env = _flaky_stack(root, tmp_path)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(root)
    s = _sel_module()
    import testing_config
    return root, s, testing_config.load(root), env


def test_the_healed_signal_names_a_heal_and_keeps_the_exit_code(tmp_path, monkeypatch):
    root, s, cfg, env = _select_repo(tmp_path, monkeypatch)
    changed = s.changed_paths(root, None)
    rc = s.run(root, cfg, changed, "branch", certify=False, touched_range=changed)
    assert rc == 0 and isinstance(rc, int) and rc.healed is True and rc.rc == 0
    # a first-run green is no heal; a red is never one
    rc = s.run(root, cfg, changed, "branch", certify=False)
    assert rc == 0 and rc.healed is False
    (Path(env["HEAL_STATE"]) / "RED").write_text("x")
    rc = s.run(root, cfg, changed, "branch", certify=False)
    assert rc == 1 and rc.healed is False


# === the train (real trees, real pytest with the heal plugin) ==============================

from test_train import _branch, _load_train, _repo  # noqa: E402
from test_train_attribution import APP, BASE_TEST, FLAKY, UNIT, _stage  # noqa: E402

FLAKY_PATH = "tests_app/test_flaky.py"


def _world(render, tmp_path, monkeypatch, passengers, *, main_files=None, red_ids=(UNIT,), file_flags=None,
           stub_gates=True, local_gates=None, origin=False):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {"git_hooks": True} if origin else {}})
    (out / ".gitignore").open("a").write("\n.pytest_cache/\n__pycache__/\n")
    (out / "app.py").write_text(APP)
    (out / "tests_app").mkdir()
    (out / "tests_app/test_base.py").write_text(BASE_TEST)
    (out / "tests_app/conftest.py").write_text(
        "import sys\nfrom pathlib import Path\nsys.path.insert(0, str(Path(__file__).parents[1]))\n")
    for rel, text in (main_files or {}).items():
        (out / rel).write_text(text)
    (out / "docs/process/testing.local.json").write_text(json.dumps({"red_ids": list(red_ids), **(file_flags or {})}))
    if local_gates:
        (out / "docs/process/gates.local.json").write_text(json.dumps(local_gates))
    _repo(out)
    if origin:  # a bare origin and the installed guard: the train's push goes through the hook
        bare = tmp_path / "origin.git"
        subprocess.run(["git", "init", "-q", "--bare", "-b", "main", str(bare)], check=True)
        _git(out, "remote", "add", "origin", str(bare))
        _git(out, "push", "-q", "--no-verify", "origin", "main")
        _git(out, "branch", "-q", "--set-upstream-to=origin/main", "main")
        _git(out, "config", "user.email", "t@t")
        _git(out, "config", "user.name", "t")
        subprocess.run([sys.executable, "scripts/process/install_hooks.py"], cwd=out, check=True,
                       capture_output=True)
    for name, files, start in passengers:
        _branch(out, name, files, start=start, tier=1, reviewed=False)
    for k in ("PYTEST_ADDOPTS", "PYTEST_XDIST_WORKER", "PYTHONPATH", "PYTEST_PLUGINS"):
        monkeypatch.delenv(k, raising=False)
    state = tmp_path / "heal-state"
    state.mkdir(exist_ok=True)
    monkeypatch.setenv("HEAL_STATE", str(state))
    monkeypatch.setenv("PYTHONDONTWRITEBYTECODE", "1")
    train = _load_train(out)
    if stub_gates:
        monkeypatch.setattr(train, "_run_gates", lambda *a, **k: True)
    return out, train, state


def _ride(out, train, tmp_path, monkeypatch, flags, red_ids=(UNIT,), *, from_file=False, suite=None,
          push=False, preflight=None):
    import testing_config
    written: list = []
    monkeypatch.setattr(train, "_write", lambda root, state, note, worker: written.append((state, worker)))
    cfg = None
    if from_file:  # the launch path of `train run`: the written testing.local.json, parsed
        _raw, cfg = train._load_train_config(out)
    elif flags:  # the parsed form of the two blocks, nothing else (a truthy cfg turns no other path on)
        cfg = {**flags, **({"train": testing_config._train_block(flags["train"])} if "train" in flags else {})}
    rc = train.run(out, suite=suite or _stage(tmp_path), deploy=None, push=push, min_candidates=1,
                   max_wait_hours=0, force=True, keep_branches=False, dry_run=False,
                   red_ids=[dict(e) for e in red_ids], cfg=cfg, preflight=preflight)
    rows = (out / ".git/process-train/phases.jsonl")
    row = json.loads(rows.read_text().splitlines()[-1]) if rows.exists() else {}
    logs = sorted((out / ".git/process-train").glob("*.log"))
    return rc, row, written, logs[-1].read_text() if logs else ""


def _has(out, obj: str, path: str) -> bool:
    return subprocess.run(["git", "-C", str(out), "cat-file", "-e", f"{obj}:{path}"],
                          capture_output=True).returncode == 0


def _certificates(out) -> list[dict]:
    store = out / ".git/process-certificates/merge"
    return [json.loads(p.read_text()) for p in sorted(store.glob("*")) if not p.name.startswith(".")] \
        if store.is_dir() else []


def _memo(out) -> list[str]:
    f = out / ".git/process-train/green-suites"
    return f.read_text().splitlines() if f.exists() else []


def _reusable(out, flags) -> list[dict]:
    """The certificates some later reader would reuse: flags off, every one (the base reads
    no field); bound, those the one predicate passes for a reader of the record's own range
    (the most permissive reader there is)."""
    import receipts
    return [r for r in _certificates(out)
            if not flags or receipts.reusable(r, {"touched": (r.get("attribution") or {}).get("touched")})[0]]


def _evidence_trees_with(out, path: str) -> set[str]:
    """Every evidence tree (HEAD's tree without the bookkeeping paths, as `certificate`
    names it) of a commit in the repository that holds `path`."""
    import tempfile
    from check_review import BOOKKEEPING
    commits = subprocess.run(["git", "-C", str(out), "rev-list", "--all"], capture_output=True,
                             text=True).stdout.split()
    trees = set()
    for c in commits:
        if not _has(out, c, path):
            continue
        with tempfile.TemporaryDirectory() as tmp:
            env = {**os.environ, "GIT_INDEX_FILE": str(Path(tmp) / "index")}
            git = lambda *a: subprocess.run(["git", "-C", str(out), *a], env=env, capture_output=True,  # noqa: E731
                                            text=True)
            git("read-tree", c)
            git("rm", "-r", "-q", "--cached", "--ignore-unmatch", "--", BOOKKEEPING)
            trees.add(git("write-tree").stdout.strip())
    return trees


def _memo_with(out, path: str) -> list[str]:
    holding = _evidence_trees_with(out, path)
    return [line for line in _memo(out) if line.split()[0] in holding]


# --- (a) a touched test that fails once and then passes on rerun -------------------------

@pytest.mark.parametrize("flags", [*_off_breaks("a touched test heals and certifies"),
                                   pytest.param(BINDING_ONLY, id="binding-only"),
                                   pytest.param("file", id="armed-from-file")])
def test_a_touched_test_red_then_green_leaves_no_reusable_green(render, tmp_path, monkeypatch, flags):
    from_file = flags == "file"
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {FLAKY_PATH: FLAKY}, "main")],
                               file_flags=ARMED if from_file else None)
    flags = ARMED if from_file else flags
    (state / "FLAKE").write_text("x")
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, flags, from_file=from_file)
    # every tree holding the touched test was red on its first run: none may be reused
    certs = [r for r in _reusable(out, flags) if _has(out, r["head"], FLAKY_PATH)]
    memo = _memo_with(out, FLAKY_PATH)
    assert not certs and not memo, (certs, memo, log[-3000:])
    if flags is ARMED:  # U7.2: the merge decision too — red before any retry, the search runs
        assert "a touched test never heals; the narrowed re-run only localizes" in log, log[-3000:]
        assert "green, but a touched test never heals" in log and row["rounds"][0]["red_path"] != "flaky"
        assert "retry_full" not in log and train.flakes.ledger(out) == []
        # the outcome, not the label: alpha is blamed, main does not take the touched flake
        assert rc == 1 and ("blocked", "alpha") in written and not _has(out, "main", FLAKY_PATH), (rc, written)
    if flags is BINDING_ONLY:  # I4 alone: the heal still merges, but leaves no reusable green
        assert row["rounds"][0]["red_path"] == "flaky" and "no merge certificate (I4)" in log, log[-3000:]


@pytest.mark.parametrize("flags", _off_breaks("a touched test whose narrowed re-run is refused heals by a "
                                               "whole re-run"))
def test_a_known_touched_id_stays_red_when_the_narrowed_rerun_is_refused(render, tmp_path, monkeypatch, flags):
    """The ids are known (the first run's sidecars name them), but the narrowed re-run is
    refused — here, the test healed within the last days. The base ladder would heal it
    blind by a whole re-run; armed, the red stands before any retry."""
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {FLAKY_PATH: FLAKY}, "main")])
    assert train.flakes.record(out, [{"event": "healed", "id": f"{FLAKY_PATH}::test_flaky", "run": "train"}])
    (state / "FLAKE").write_text("x")
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, flags)
    assert "no narrowed re-run" in log, log[-3000:]
    assert "a touched test never heals; no retry" in log and "retry_full" not in log, log[-3000:]
    assert rc == 1 and ("blocked", "alpha") in written and not _has(out, "main", FLAKY_PATH), (rc, written)


# --- (b) an unattributed failure: unknown ids follow the base decision ---------------------

@pytest.mark.parametrize("flags", [
    pytest.param(None, marks=pytest.mark.xfail(strict=True, reason="base: a whole re-run's green is memo + "
                                                                   "plain certificate"), id="off"),
    pytest.param(ARMED, id="armed"),
    pytest.param(BINDING_ONLY, id="binding-only"),
])
def test_an_unattributed_red_then_green_leaves_no_reusable_green(render, tmp_path, monkeypatch, flags):
    """No `narrow`: the failed ids are never named, the retry is the whole suite."""
    plain = ()
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {"src/b.py": "b = 1\n"}, "main")],
                               main_files={FLAKY_PATH: FLAKY}, red_ids=plain)
    (state / "FLAKE").write_text("x")
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, flags, red_ids=plain)
    red_tree_certs = [r for r in _reusable(out, flags) if _has(out, r["head"], "src/b.py")]
    assert not red_tree_certs and not _memo_with(out, "src/b.py"), (red_tree_certs, _memo(out), log[-3000:])
    # U7.2: unknown ids follow the base merge decision — the untouched flake on main does
    # not blame the innocent passenger; the merge leaves no receipt, the push runs the suite
    assert row["rounds"][0]["red_path"] == "flaky" and rc == 0, (row.get("rounds"), log[-2000:])
    assert ("blocked", "alpha") not in written and _has(out, "main", "src/b.py")


# --- (c) reuse with a different comparison range ------------------------------------------

def test_a_healed_untouched_certificate_is_reused_only_under_its_own_range(render, tmp_path, monkeypatch):
    """Armed: the untouched flaky test on main heals (named, ledgered); its certificate binds
    the touched set of base...tree. The reader's predicate hits only with that set."""
    import receipts
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {"src/b.py": "b = 1\n"}, "main")],
                               main_files={FLAKY_PATH: FLAKY})
    (state / "FLAKE").write_text("x")
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, ARMED)
    assert rc == 0 and row["rounds"][0]["red_path"] == "flaky", (row.get("rounds"), log[-3000:])
    (cert,) = [r for r in _certificates(out) if r.get("retried")]
    att = cert["attribution"]
    assert att["heal_policy"] == receipts.HEAL_POLICY and att["healed"] == [f"{FLAKY_PATH}::test_flaky"]
    same = receipts.touched(out, att["base"], cert["head"])  # base...tree, as the train reads it
    assert "src/b.py" in same and att["touched"] == receipts.digest(same), (att, log[-2000:])
    env: dict = {}  # `env` is not bound in this release
    assert "env" not in att, att
    assert receipts.reusable(cert, {**receipts.reader_of(same), **env})[0]
    for other in (frozenset(), same | {FLAKY_PATH}, None):  # a base check; a range touching the test; unread
        assert not receipts.reusable(cert, {**receipts.reader_of(other), **env})[0], other
    assert not receipts.reusable(cert, env)[0]  # a reader that supplies no range is bound


@pytest.mark.parametrize("flags", _off_breaks("a tree stamp is reused under another comparison base"))
def test_a_push_stamp_is_not_reused_under_another_comparison_range(render, tmp_path, flags):
    """The real hook: the same tree pushed from two forks. `feature` forks from main@M1 (which
    added lib.txt) and changes app/code.py; `twin` forks from M0 and carries both in one commit
    — the same tree, a wider range. Bound, the twin's push runs its tests again."""
    from test_pre_push import _make_project, _probe, _push, _write
    out, bare, git = _make_project(render, tmp_path)
    cfg = json.loads((out / "docs/process/testing.local.json").read_text())
    if flags:
        cfg.update(flags)
        _write(out, "docs/process/testing.local.json", json.dumps(cfg))
    git("checkout", "-q", "main")
    git("commit", "-qam", "cfg", check=False)
    m0 = git("rev-parse", "HEAD").stdout.strip()
    _write(out, "app/lib.txt", "lib\n")
    git("add", "-A")
    git("commit", "-qm", "lib")
    git("push", "-q", "--no-verify", "origin", "main")
    git("branch", "-q", "-D", "feature")
    git("checkout", "-q", "-b", "feature")
    _write(out, "app/code.py", "x = 2\n")
    git("commit", "-qam", "feat")
    r1 = _push(git, "origin", "feature")
    assert r1.returncode == 0, r1.stderr
    assert any(line.startswith("t") for line in _probe(tmp_path)), r1.stderr  # tests ran
    git("checkout", "-q", "-b", "twin", m0)
    _write(out, "app/lib.txt", "lib\n")
    _write(out, "app/code.py", "x = 2\n")
    git("add", "-A")
    git("commit", "-qm", "twin")
    assert git("rev-parse", "twin^{tree}").stdout == git("rev-parse", "feature^{tree}").stdout
    r2 = _push(git, "origin", "twin")
    assert r2.returncode == 0, r2.stderr
    assert any(line.startswith("t") for line in _probe(tmp_path)), r2.stderr  # I4: ran again


def test_a_bound_push_stamp_is_still_reused_on_the_same_tree_and_base(render, tmp_path):
    """Positive control: binding narrows reuse, it does not end it — the same tree on the
    same base (a reworded commit) is tested once."""
    from test_pre_push import _make_project, _probe, _push, _write
    out, _bare, git = _make_project(render, tmp_path)
    cfg = json.loads((out / "docs/process/testing.local.json").read_text()) | ARMED
    _write(out, "docs/process/testing.local.json", json.dumps(cfg))
    git("commit", "-qam", "arm")
    r1 = _push(git, "origin", "feature")
    assert r1.returncode == 0 and any(line.startswith("t") for line in _probe(tmp_path)), r1.stderr
    git("commit", "-q", "--amend", "-m", "arm, reworded")
    r2 = _push(git, "-f", "origin", "feature")
    assert r2.returncode == 0 and "passed this push before (branch, code) — gates only" in r2.stderr, r2.stderr
    assert not any(line.startswith("t") for line in _probe(tmp_path)), r2.stderr


# --- (d) a kill between the run result and the receipt write -------------------------------

class Killed(BaseException):
    """A kill at a write point: no `except Exception` catches it."""


@pytest.mark.parametrize("flags", [pytest.param(None, id="off"), pytest.param(ARMED, id="armed")])
@pytest.mark.parametrize("point", ["before-certificate", "at-replace"])
def test_a_kill_after_a_heal_before_the_certificate_leaves_no_reusable_green(render, tmp_path, monkeypatch,
                                                                             flags, point):
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {"src/b.py": "b = 1\n"}, "main")],
                               main_files={FLAKY_PATH: FLAKY})
    certificate = train.certificate  # the module the train under test calls
    (state / "FLAKE").write_text("x")
    if point == "before-certificate":
        real = certificate.write

        def write(*a, **k):
            if k.get("retried"):
                raise Killed()
            return real(*a, **k)
        monkeypatch.setattr(certificate, "write", write)
    else:
        real_replace = os.replace

        def replace(src, dst, *a, **k):
            if "process-certificates" in str(dst):
                raise Killed()
            return real_replace(src, dst, *a, **k)
        monkeypatch.setattr(certificate.os, "replace", replace)
    with pytest.raises(Killed):
        _ride(out, train, tmp_path, monkeypatch, flags)
    assert [e["id"] for e in train.flakes.ledger(out)] == [f"{FLAKY_PATH}::test_flaky"]  # ledger first
    healed = [r for r in _reusable(out, flags) if _has(out, r["head"], "src/b.py")]
    assert not healed and not _memo_with(out, "src/b.py")


@pytest.mark.parametrize("flags", _off_breaks("the memo of a red-then-green tree is written before the "
                                               "certificate; a kill between them leaves it", BINDING_ONLY))
def test_a_kill_after_a_whole_rerun_green_leaves_no_memo(render, tmp_path, monkeypatch, flags):
    plain = ()  # no `red_ids`: the failed ids are never named, the retry is the whole suite
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {"src/b.py": "b = 1\n"}, "main")],
                               main_files={FLAKY_PATH: FLAKY}, red_ids=plain)
    (state / "FLAKE").write_text("x")
    real = train._certify_merge

    def certify(*a, **k):
        if _memo(out):
            raise Killed()
        return real(*a, **k)
    monkeypatch.setattr(train, "_certify_merge", certify)
    try:
        _ride(out, train, tmp_path, monkeypatch, flags, red_ids=plain)
    except Killed:
        pass
    assert not _memo_with(out, "src/b.py"), _memo(out)


# --- the gate red→green taint (U6.1, decided fail-closed) ----------------------------------

@pytest.mark.parametrize("flags", _off_breaks("a gate flake's second run writes a clean gate stamp",
                                              BINDING_ONLY))
def test_a_gate_red_then_green_writes_no_reusable_gate_stamp(render, tmp_path, monkeypatch, flags):
    """The train's gate flake: red, then green on the same head. The second run must not
    cache (`--no-cache`: the gate runner neither reads nor writes its stamp)."""
    out, train, _state = _world(render, tmp_path, monkeypatch, [("alpha", {"src/b.py": "b = 1\n"}, "main")],
                                stub_gates=False)
    runs: list = []
    real_sh = train._sh

    def sh(wt, command, log, *a, **k):
        if "fake_gate_runner" in command:
            head = subprocess.run(["git", "-C", str(wt), "rev-parse", "HEAD"], capture_output=True,
                                  text=True).stdout.strip()
            runs.append((head, "--no-cache" in command))
            return "red" if len(runs) == 1 else "green"
        return real_sh(wt, command, log, *a, **k)
    monkeypatch.setattr(train, "_sh", sh)
    monkeypatch.setattr(train, "gate_runner_argv", lambda wt: [sys.executable, "fake_gate_runner.py"])
    rc, _row, _written, log = _ride(out, train, tmp_path, monkeypatch, flags)
    assert rc == 0 and len(runs) >= 2 and runs[0][0] == runs[1][0], (runs, log[-2000:])
    assert "gate flake" in log, log[-2000:]
    # the retry, and every later gate run of that head in this invocation, is uncached
    assert all(no_cache for head, no_cache in runs[1:] if head == runs[0][0]), runs


# --- the branch-push heal: the healed signal reaches the hook (H6) --------------------------

@pytest.mark.parametrize("flags", _off_breaks("a branch push green only through a heal writes the push stamps",
                                              BINDING_ONLY))
def test_a_branch_push_heal_writes_no_push_stamp(render, tmp_path, flags):
    from test_pre_push import _make_project, _push, _write
    from test_test_select import _FLAKY_RUNNER, _FLAKY_TESTS
    out, _bare, git = _make_project(render, tmp_path)
    ut = tmp_path / "ut"
    ut.mkdir()
    (ut / "test_unit.py").write_text(_FLAKY_TESTS)
    state = tmp_path / "heal-state"
    state.mkdir()
    _write(out, "app/run.py", _FLAKY_RUNNER)
    stack = {"paths": ["app/"], "runner": [sys.executable, "app/run.py", "{paths}"],
             "tests": ["app_tests/test_*.py"], "map": [{"from": "app/*.py", "to": ["app_tests"]}],
             "unmapped": "skip"}
    cfg = {"stacks": {"app": stack}, "red_ids": [{"stack": "app", "narrow": True}], **(flags or {})}
    _write(out, "docs/process/testing.local.json", json.dumps(cfg))
    _write(out, "app/code.py", "x = 3\n")
    git("add", "-A")
    git("commit", "-qm", "flaky stack")
    (state / "FLAKE").write_text("x")
    env = {"UT": str(ut / "test_unit.py"), "HEAL_STATE": str(state), "PYTEST_ADDOPTS": "", "PYTHONPATH": "",
           "PYTEST_PLUGINS": ""}
    r = _push(git, "origin", "feature", env=env)
    assert r.returncode == 0 and "flaky" in (r.stdout + r.stderr), r.stdout + r.stderr
    head = git("rev-parse", "HEAD").stdout.strip()
    common = Path(git("rev-parse", "--path-format=absolute", "--git-common-dir").stdout.strip())
    stamps = (common / "process-push-ok").read_text().splitlines() if (common / "process-push-ok").exists() else []
    tree = git("rev-parse", "HEAD^{tree}").stdout.strip()
    assert not [s for s in stamps if head in s or tree in s], stamps


# --- the shared certifying path (finish, test_select): real pytest, the heal plugin --------

from test_flakes import FLAKY as FLAKY_ID, heal, repo  # noqa: E402,F401  (fixtures)


@pytest.mark.parametrize("touched, healed", [
    pytest.param("off", True, id="off"),                        # the base: heals
    pytest.param(frozenset({"elsewhere.py"}), True, id="untouched"),
    pytest.param(frozenset({"tu/test_u.py"}), False, id="touched"),
    pytest.param(None, True, id="range-unread"),                # unknown: the base decision
])
def test_the_certifying_path_never_heals_a_touched_id(heal, monkeypatch, touched, healed):  # noqa: F811
    import functools
    if touched != "off":
        monkeypatch.setattr(heal.f, "certifying_run", functools.partial(heal.f.certifying_run, touched=touched))
    r = heal.go(flake=["FLAKE"])
    assert (r.state == "green" and r.retried == (FLAKY_ID,)) is healed, (r, heal.said[-4:])
    if not healed:
        assert r.state == "red" and "never heals" in " ".join(heal.said), heal.said[-4:]
        assert heal.f.ledger(heal.repo) == []  # nothing counted as a heal, before any re-run
        assert not any("the run once more" in s for s in heal.said), heal.said
    else:
        import receipts
        # bound, an unknown id leaves no receipt: the writer's constructor refuses it
        assert (receipts.attribution(touched if touched != "off" else frozenset(), r.retried,
                                     root=heal.repo, rootkeys=r.rootkeys) is None) is (touched is None)


# --- positive controls on the certifying path: a bound clean receipt is still reused ------

def test_a_bound_test_select_certificate_is_written_attributed_and_reused(tmp_path, monkeypatch):
    import subprocess as sp
    from test_test_select import BACKEND, SEL, _change
    files = {rel: "x = 1\n" for rel in ("backend/src/app/api/util.py", "backend/tests/api/test_api.py")}
    files["docs/process/testing.local.json"] = json.dumps({"stacks": {"backend": BACKEND}, **ARMED})
    files[".gitignore"] = "ran-backend*\n"  # what the probe runner leaves
    root = _commit_repo(tmp_path / "r", files)
    _git(root, "checkout", "-q", "-b", "feature")
    _change(root, "backend/src/app/api/util.py")
    env = {**os.environ, "PYTHONDONTWRITEBYTECODE": "1"}
    run = lambda: sp.run([sys.executable, str(SEL), "run", "--certify"], cwd=root, capture_output=True,  # noqa: E731
                         text=True, env=env)
    r1 = run()
    assert r1.returncode == 0 and "push certificate written" in r1.stdout, r1.stdout + r1.stderr
    common = Path(_git(root, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    (rec,) = [json.loads(p.read_text()) for p in (common / "process-certificates/push").iterdir()]
    assert rec["attribution"]["heal_policy"] == 1 and rec["attribution"]["healed"] == [], rec
    r2 = run()
    assert r2.returncode == 0 and "no tests run" in r2.stdout, r2.stdout + r2.stderr
    assert "certificate" in r2.stdout


def test_a_bound_heal_of_an_unknown_id_writes_no_certificate(tmp_path, monkeypatch):
    """The `_flaky_stack` test lives outside the repository: its id cannot be named, so
    the heal follows the base decision (green) and, bound, leaves no certificate."""
    import subprocess as sp
    from test_test_select import BACKEND, SEL, _flaky_stack
    files = {rel: "x = 1\n" for rel in ("backend/src/app/api/util.py", "backend/tests/api/test_api.py")}
    files["docs/process/testing.local.json"] = json.dumps({"stacks": {"backend": BACKEND}})
    root = _commit_repo(tmp_path / "r", files)
    _git(root, "checkout", "-q", "-b", "feature")
    env = _flaky_stack(root, tmp_path)
    cfg = json.loads((root / "docs/process/testing.local.json").read_text()) | ARMED
    (root / "docs/process/testing.local.json").write_text(json.dumps(cfg))
    _git(root, "commit", "-qam", "arm")
    r = sp.run([sys.executable, str(SEL), "run", "--certify"], cwd=root, capture_output=True, text=True,
               env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **env})
    assert r.returncode == 0 and "flaky" in r.stdout, r.stdout + r.stderr
    assert "no certificate — a healed failure is touched or cannot be attributed (I4)" in r.stdout, r.stdout


# --- review B4-r1 #4/#9: a touched red through the real entry points ----------------------

@pytest.mark.parametrize("entry", ["finish", "merge-cli"])
@pytest.mark.parametrize("flags", _off_breaks("a touched flaky test heals to green"))
def test_a_touched_red_never_heals_through_finish_or_the_merge_cli(render, tmp_path, entry, flags):
    """`tu/test_u.py` is added on the feature branch (touched since the fork); its test
    fails once. Armed, `finish --tests` and `test_select.py run --class merge --certify`
    (the range from `--base`) stay red and certify nothing; the base heals it green."""
    from test_finish import _heal_repo, _merge_certificate
    argv = None
    if entry == "merge-cli":
        argv = ["scripts/process/test_select.py", "run", "--class", "merge", "--certify", "--base", "main"]
    out, suite, r = _heal_repo(render, tmp_path, cfg_extra=flags or {}, argv=argv)
    assert r.returncode == 1, r.stdout + r.stderr
    assert "never heals" in r.stdout + r.stderr, r.stdout + r.stderr
    assert _merge_certificate(out, suite) is None


_GATE_FLAKE = """import os, subprocess, sys
from pathlib import Path
state = Path(os.environ["HEAL_STATE"])
head = subprocess.run(["git", "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
with (state / "gate-runs").open("a") as f:
    f.write(head + "\\n")
flake = state / "GATE_FLAKE"
if flake.exists():
    flake.unlink()
    (state / "gate-red-head").write_text(head)
    print("gate-flake: FAIL once")
    sys.exit(1)
print("gate-flake: OK")
"""


@pytest.mark.parametrize("flags", _off_breaks("a gate red then green on one head writes a reusable gate stamp",
                                              BINDING_ONLY))
def test_a_real_gate_flake_leaves_no_stamp_of_its_head(render, tmp_path, monkeypatch, flags):
    """Review B4-r1 #9: the real gate runner on a train gate retry — a local gate red once,
    then green on the same head. The runner's own stamp store holds no stamp of that head."""
    for k in ("CI", "GITHUB_ACTIONS", "SKIP_SBOM"):
        monkeypatch.delenv(k, raising=False)
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {"src/b.py": "b = 1\n"}, "main")],
                               main_files={"scripts/gate_flake.py": _GATE_FLAKE}, stub_gates=False,
                               local_gates={"gate-flake": {"module": None, "command": ["scripts/gate_flake.py"]}})
    (state / "GATE_FLAKE").write_text("x")
    rc, _row, _written, log = _ride(out, train, tmp_path, monkeypatch, flags)
    runs = (state / "gate-runs").read_text().split()
    red_head = (state / "gate-red-head").read_text().strip()
    assert rc == 0 and runs.count(red_head) >= 2 and "gate flake" in log, (rc, runs, log[-3000:])
    store = out / ".git/process-gates-ok"
    heads = [json.loads(p.read_text()).get("head") for p in store.iterdir() if not p.name.startswith(".")] \
        if store.is_dir() else []
    assert red_head not in heads, (heads, log[-2000:])


# --- review B4-r1 #6: an id is attributed by its session rootdir, not its bare name --------

def test_one_bare_id_failing_under_two_rootdirs_is_touched_if_either_is(tmp_path):
    """Two sessions (rootdirs `a/` and `b/`) fail the same bare id; only `b/`'s file is in
    the range. The id is touched, whichever session the sidecars list last."""
    import time

    import flakes
    import receipts
    proj = tmp_path / "repo"
    (proj / "a").mkdir(parents=True)
    (proj / "b").mkdir()
    folder = tmp_path / "attempt"
    first = folder / "first"
    first.mkdir(parents=True)
    tid = "tests/test_x.py::test_one"
    for n, sub in enumerate(("b", "a")):  # the touched session first: a last-wins map loses it
        (first / f"{n:04d}.claim").write_text("")
        (first / f"{n:04d}.json").write_text(json.dumps(
            {"n": n, "attempt": "att", "failed": [tid], "key": [str(proj / sub), "x"]}))
    got = flakes.failed_ids(folder, "att", time.time() - 60)
    assert got is not None
    ids, rootkeys = got
    hit, unknown = receipts.classify(ids, {"b/tests/test_x.py"}, proj, rootkeys)
    assert tid in hit and not unknown


# --- review B4-r3 #5: a measure-only report is no touched evidence; a partial sidecar set --

_LASTFAILED = {"stage": "unit", "lastfailed": ".pytest_cache/v/cache/lastfailed", "rootdir": "."}


def _cache_stage(tmp_path):
    """The unit stage, but pytest keeps its cache: `lastfailed` names the failed ids."""
    from test_train import _UNIT_STAGE
    script = tmp_path / "stage_cache.py"
    script.write_text(_UNIT_STAGE.replace('"-p", "no:cacheprovider", ',
                                          '"--rootdir", ".", "-o", "cache_dir=.pytest_cache", '))
    assert script.read_text() != _UNIT_STAGE
    return f"{sys.executable} {script} tests_app"


@pytest.mark.parametrize("flags", [pytest.param(None, id="off"), pytest.param(ARMED, id="armed")])
def test_a_measure_only_report_is_no_touched_evidence(render, tmp_path, monkeypatch, flags):
    """Review B4-r3 #5: no `narrow`, so no sidecars of this attempt; the project's `red_ids`
    `lastfailed` (which an earlier run may have left) is not read as touched evidence. The
    ids are unknown: the base decision (the whole re-run), and armed no reusable receipt of
    that tree — the documented residual: a measure-only project gets no receipt, never a
    false one."""
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {FLAKY_PATH: FLAKY}, "main")],
                               red_ids=(_LASTFAILED,))
    (state / "FLAKE").write_text("x")
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, flags, red_ids=(_LASTFAILED,),
                                  suite=_cache_stage(tmp_path))
    assert "a touched test never heals" not in log, log[-3000:]
    assert rc == 0 and _has(out, "main", FLAKY_PATH), (rc, written, log[-3000:])
    if flags:
        assert not [r for r in _reusable(out, flags) if _has(out, r["head"], FLAKY_PATH)], log[-3000:]
        assert not _memo_with(out, FLAKY_PATH), _memo(out)


def test_a_partial_sidecar_set_keeps_the_ids_it_names(tmp_path):
    """One session finished and named its failed id; another never wrote its sidecar. The
    finished session's id is still known (the base read: nothing known)."""
    import time

    import flakes
    first = tmp_path / "attempt/first"
    first.mkdir(parents=True)
    tid = "tests/test_x.py::test_one"
    (first / "0000.claim").write_text("")
    (first / "0000.json").write_text(json.dumps({"n": 0, "attempt": "att", "failed": [tid],
                                                 "key": [str(tmp_path / "repo"), "x"]}))
    (first / "0001.claim").write_text("")  # claimed, never written: an unfinished session
    got = flakes.failed_ids(tmp_path / "attempt", "att", time.time() - 60)
    assert got is not None and got[0] == [tid], got


# --- review B4-r2 #3: a red that started dirty still taints its committed tree ---------------

@pytest.mark.parametrize("flags", _off_breaks("a red run that started dirty leaves the clean rerun's green "
                                              "reusable", BINDING_ONLY))
def test_a_red_that_started_dirty_taints_its_commit(render, tmp_path, monkeypatch, flags):
    """A one-time preflight leaves an untracked file: the first suite run starts dirty and
    goes red; the clean rebuild of the same commit goes green. Bound, that green is no
    reusable receipt."""
    plain = ()
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {"src/b.py": "b = 1\n"}, "main")],
                               main_files={FLAKY_PATH: FLAKY}, red_ids=plain)
    (state / "FLAKE").write_text("x")
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, flags, red_ids=plain,
                                  preflight="touch preflight-left-this.txt")
    assert "before the suite" in log, log[-3000:]  # the first run started dirty
    red_tree_certs = [r for r in _reusable(out, flags) if _has(out, r["head"], "src/b.py")]
    assert not red_tree_certs and not _memo_with(out, "src/b.py"), (red_tree_certs, _memo(out), log[-3000:])


# --- review B4-r2 #5: the gate taint reaches the push hook ----------------------------------

@pytest.mark.parametrize("flags", _off_breaks("the push hook writes a reusable gate stamp of a gate-flake head",
                                              BINDING_ONLY))
def test_a_gate_flake_head_pushed_by_the_train_leaves_no_stamp(render, tmp_path, monkeypatch, flags):
    """`train --push`: a local gate red once, green on the retry, the same head pushed
    through the installed hook. Bound, neither the train nor the hook leaves a gate stamp
    of that head."""
    for k in ("CI", "GITHUB_ACTIONS", "SKIP_SBOM"):
        monkeypatch.delenv(k, raising=False)
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {"src/b.py": "b = 1\n"}, "main")],
                               main_files={"scripts/gate_flake.py": _GATE_FLAKE}, stub_gates=False, origin=True,
                               local_gates={"gate-flake": {"module": None, "command": ["scripts/gate_flake.py"]}},
                               file_flags=flags)  # the hook reads the committed config
    (state / "GATE_FLAKE").write_text("x")
    rc, _row, _written, log = _ride(out, train, tmp_path, monkeypatch, flags, push=True, from_file=True)
    runs = (state / "gate-runs").read_text().split()
    red_head = (state / "gate-red-head").read_text().strip()
    pushed = subprocess.run(["git", "--git-dir", str(tmp_path / "origin.git"), "rev-parse", "main"],
                            capture_output=True, text=True).stdout.strip()
    assert rc == 0 and pushed == red_head and runs.count(red_head) >= 3, (rc, pushed, runs, log[-3000:])
    store = out / ".git/process-gates-ok"
    heads = [json.loads(p.read_text()).get("head") for p in store.iterdir() if not p.name.startswith(".")] \
        if store.is_dir() else []
    assert red_head not in heads, (heads, log[-2000:])


# --- review B4-r3 #4: an aborted attempt's finished sessions are classified before any repeat --

_KILL_ONCE = '''k = Path(os.environ["HEAL_STATE"]) / "KILL"
if rc and k.exists():
    k.unlink()
    with open(os.environ["PROCESS_SUITE_ABORT"], "a") as fh:
        fh.write("watchdog tests_app 10 8.2\\n")
sys.exit(rc)
'''


def _abort_once_stage(tmp_path):
    """The unit stage, but a red run while KILL exists also aborts (an environment marker)."""
    from test_train import _UNIT_STAGE
    script = tmp_path / "stage_abort.py"
    script.write_text(_UNIT_STAGE.replace("sys.exit(rc)\n", _KILL_ONCE))
    assert script.read_text() != _UNIT_STAGE
    (tmp_path / "heal-state").mkdir(exist_ok=True)
    return f"{sys.executable} {script} tests_app"


@pytest.mark.parametrize("flags", _off_breaks("a touched failure of an aborted run heals by the abort's repeat"))
def test_the_train_classifies_an_aborted_runs_touched_failure_before_the_repeat(render, tmp_path, monkeypatch,
                                                                               flags):
    """The touched flaky test fails and the run aborts (a marker). Flags off the base waits
    and repeats; the repeat is green and merges. Armed, the finished session named the
    touched id: red now, no repeat."""
    out, train, state = _world(render, tmp_path, monkeypatch, [("alpha", {FLAKY_PATH: FLAKY}, "main")])
    (state / "FLAKE").write_text("x")
    (state / "KILL").write_text("x")
    monkeypatch.setattr(train.os, "getloadavg", lambda: (0.0, 0.0, 0.0), raising=False)  # an idle host: no wait
    monkeypatch.setattr(train, "_abort_sleep", lambda s: None)
    rc, row, written, log = _ride(out, train, tmp_path, monkeypatch, flags, suite=_abort_once_stage(tmp_path))
    assert "the aborted run counts red, no repeat" in log and "repeating the run" not in log, log[-3000:]
    assert rc == 1 and ("blocked", "alpha") in written and not _has(out, "main", FLAKY_PATH), (rc, written)


@pytest.mark.parametrize("flags", _off_breaks("the green repeat of an aborted run leaves a reusable receipt",
                                              BINDING_ONLY))
def test_the_green_repeat_of_an_aborted_train_run_is_no_receipt(render, tmp_path, monkeypatch, flags):
    """The first suite run aborts; its repeat is green and merges. Bound, the aborted
    attempt's failures are not all known: no memo and no reusable certificate."""
    from test_train import _aborting
    r = _aborting(render, tmp_path, monkeypatch, n=1, cfg=flags, sh=lambda sub, cmd, nth: "abort" if nth == 1
                  else "green")
    assert "repeating the run" in r.log, r.log[-2000:]
    assert [c["attribution"] for c in r.certs] == [False] and not _memo(r.out), (r.certs, _memo(r.out))


@pytest.mark.parametrize("touched", ["off", frozenset({"elsewhere.py"}), frozenset({"tu/test_u.py"})],
                         ids=["off", "untouched", "touched"])
def test_the_certifying_path_classifies_a_killed_attempt_before_its_repeat(heal, monkeypatch, touched):  # noqa: F811
    """The flaky test fails, then the run is killed for memory (137). Touched: red before the
    repeat. Otherwise the repeat runs and is green — marked `repeated`, so a bound writer
    (`finish`, `test_select`) writes no receipt."""
    import functools
    if touched != "off":
        monkeypatch.setattr(heal.f, "certifying_run", functools.partial(heal.f.certifying_run, touched=touched))
    (heal.state / "KILL").write_text("x")
    kill = [sys.executable, "-c", "import os, pathlib, sys; k = pathlib.Path(os.environ['STATE']) / 'KILL'; "
                                  "sys.exit(137 if k.exists() and (k.unlink() or True) else 0)"]
    r = heal.go(flake=["FLAKE"], after_first=[kill])
    if touched == frozenset({"tu/test_u.py"}):
        assert r.state == "red" and "no repeat of the killed run" in " ".join(heal.said), (r, heal.said[-4:])
        assert len(heal.runs()) == 1, heal.runs()
    else:
        assert r.state == "green" and r.repeated and len(heal.runs()) == 2, (r, heal.runs(), heal.said[-4:])


def test_a_bound_writer_refuses_a_repeated_green(tmp_path, monkeypatch):
    """`test_select._certify` under binding: a green marked `repeated` writes no certificate."""
    import flakes
    import test_select as ts
    root = _commit_repo(tmp_path / "r", {"a.py": "a = 1\n", "docs/process/testing.local.json": json.dumps(
        {"stacks": {}, **BINDING_ONLY})})
    import testing_config
    cfg = testing_config.load(root)
    said: list[str] = []
    monkeypatch.setattr("builtins.print", lambda *a, **k: said.append(" ".join(map(str, a))))
    import certificate
    rc = ts._certify(root, cfg, True, certificate.evidence_tree(root), klass="branch",
                     healed=flakes.RunResult("green", "exit 0", repeated=True), bind={"range": frozenset()})
    assert rc == 0 and any("the green came on a repeated run" in s for s in said), said


@pytest.mark.parametrize("flags", _off_breaks("finish certifies the green repeat of a killed run", BINDING_ONLY))
def test_finish_writes_no_certificate_for_the_green_repeat_of_a_killed_run(render, tmp_path, flags):
    """`finish --tests`: the merge suite is killed for memory (137) once, its repeat is
    green and merges. Bound, the killed attempt's failures are not known: no certificate."""
    from test_finish import _heal_repo, _merge_certificate
    kill = tmp_path / "kill_once.py"
    once = tmp_path / "KILL"
    once.write_text("x")
    kill.write_text("import pathlib, subprocess, sys\n"
                    f"k = pathlib.Path({str(once)!r})\n"
                    "if k.exists():\n    k.unlink()\n    sys.exit(137)\n"
                    "sys.exit(subprocess.run([sys.executable, 'suite.py']).returncode)\n")
    suite = f"{sys.executable} {kill}"
    out, _suite, r = _heal_repo(render, tmp_path, flake=False, cfg_extra={"merge_suite": suite, **(flags or {})})
    assert r.returncode == 0 and "killed for memory" in r.stdout + r.stderr, r.stdout + r.stderr
    assert _merge_certificate(out, suite) is None, r.stdout
    assert "the green came on a repeated run" in r.stdout, r.stdout


def test_a_narrowed_heal_after_a_memory_repeat_keeps_the_repeated_mark(heal):  # noqa: F811
    """B4 verify #4: the first attempt is killed for memory before any test runs; the repeat
    fails the flaky test once and heals it by the narrowed re-run. The healed green still
    says `repeated`, so a bound writer certifies nothing."""
    once = heal.state / "KILL"
    once.write_text("x")
    kill = ["!", sys.executable, "-c", f"import pathlib, sys; k = pathlib.Path({str(once)!r}); "
                                       "sys.exit(137 if k.exists() and (k.unlink() or True) else 0)"]
    r = heal.go({"unit": [kill, ["tu/test_u.py"], ["tu/test_v.py"]]}, flake=["FLAKE"])
    assert r.state == "green" and r.retried == (FLAKY_ID,), (r, heal.said[-4:])
    assert r.repeated, r
