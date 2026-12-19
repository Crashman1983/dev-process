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


# === v2.136 B · Q: a quarantined red never becomes a reusable green (#490) ==================
# The store is `<git-common-dir>/process-quarantine.json`, outside every tree; only the
# local branch push reads it, under `checks.quarantine`. Every armed case first runs a
# base-valid control (no new key); on the base the arm step's ConfigError (exit 2) is
# what makes the change assertion fail.

Q_ID = "app_tests/test_q.py::test_q"
Q_TESTS = """import os
from pathlib import Path


def test_ok():
    with open(os.environ["PROBE"], "a") as fh:
        fh.write("t suite\\n")


def test_q():
    assert not (Path(os.environ["HEAL_STATE"]) / "RED_Q").exists(), "quarantined red"
"""
Q_STACK = {"paths": ["app/"], "runner": [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", "{paths}"],
           "tests": ["app_tests/test_*.py"], "map": [{"from": "app/*.py", "to": ["app_tests"]}], "unmapped": "skip"}
Q_ARMED = {"checks": {"quarantine": True}}
Q_ENV = {"PYTEST_ADDOPTS": "", "PYTHONPATH": "", "PYTEST_PLUGINS": ""}


def _q_iso(seconds: float) -> str:
    import datetime as dt
    t = dt.datetime.now(dt.timezone.utc) + dt.timedelta(seconds=seconds)
    return t.strftime("%Y-%m-%dT%H:%M:%SZ")


def _q_entry(tid=Q_ID, **over) -> dict:
    return {"file": tid.split("::")[0], "id": tid, "issue": "#7", "added": _q_iso(-3600),
            "until": _q_iso(7 * 86400), "from": "main", **over}


def _q_store(out: Path, entries) -> Path:
    path = out / ".git/process-quarantine.json"
    path.write_text(json.dumps({"entries": list(entries)}))
    return path


def _q_project(render, tmp_path, *, stacks=None, main_files=None, red=True, exe=()):
    """The rendered project with a bare origin and the installed hook, on `feature`.
    The quarantined test lives on main (untouched by the branch); RED_Q makes it red."""
    from test_pre_push import _make_project, _write
    out, bare, git = _make_project(render, tmp_path)
    git("checkout", "-q", "main")
    files = {"pytest.ini": "[pytest]\n", "app_tests/test_q.py": Q_TESTS, **(main_files or {})}
    for rel, text in files.items():
        _write(out, rel, text)
    for rel in exe:
        (out / rel).chmod(0o755)
    git("add", "-A")
    git("commit", "-qm", "quarantine fixtures")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "feature")
    git("rebase", "-q", "main")
    state = tmp_path / "heal-state"
    state.mkdir(exist_ok=True)
    if red:
        (state / "RED_Q").write_text("x")
    cfg = {"stacks": stacks or {"app": Q_STACK}, "red_ids": [{"stack": n, "narrow": True} for n in (stacks or {"app": 0})]}
    return out, bare, git, state, cfg


def _q_config(out, git, cfg, flags=None, message="config"):
    from test_pre_push import _write
    _write(out, "docs/process/testing.local.json", json.dumps({**cfg, **(flags or {})}))
    git("add", "-A")
    git("commit", "-qm", message)
    return git("rev-parse", "HEAD").stdout.strip()


def _q_stores(out) -> dict:
    """The stores a reusable green lives in: push stamps, certificates, publish proofs."""
    common = out / ".git"
    found = {}
    for p in [common / "process-push-ok", *(common / "process-certificates").rglob("*"),
              *common.rglob("publish-proof/*")]:
        if p.is_file() and not p.name.startswith(".lock"):
            found[str(p.relative_to(common))] = p.read_bytes()
    return found


def _q_ledger(out) -> list[dict]:
    p = out / ".git/process-flakes.jsonl"
    return [json.loads(ln) for ln in p.read_text().splitlines() if ln.strip()] if p.exists() else []


def test_a_kill_after_the_suppression_ledger_append_leaves_nothing_reusable(render, tmp_path, monkeypatch):
    """AC-7 (I4 crash point): the hook in-process, killed right after the `suppressed`
    ledger append. Nothing reusable is left: no push stamp, certificate or publish proof."""
    from _helpers import TEMPLATE_SCRIPTS, load_script
    from test_pre_push import _env
    out, _bare, git, state, cfg = _q_project(render, tmp_path)
    _q_store(out, [_q_entry()])
    for k, v in {**Q_ENV, "PROBE": str(tmp_path / "probe"), "HEAL_STATE": str(state),
                 "PYTHONDONTWRITEBYTECODE": "1"}.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(out)
    mod = load_script(TEMPLATE_SCRIPTS / "pre_push.py")
    import flakes
    real = flakes.record
    appended: list = []

    def record(root, entries):
        ok = real(root, entries)
        if any(e.get("event") == "suppressed" for e in entries):
            appended.append(ok)
            raise Killed()
        return ok
    monkeypatch.setattr(flakes, "record", record)

    def push(head):
        line = mod.merge_route.RefLine("refs/heads/feature", head, "refs/heads/feature", "0" * 40)
        return mod.run(out, [line], _env(tmp_path, Q_ENV))
    # the base control: flags off, the quarantined red is red, nothing appended or stamped
    head = _q_config(out, git, cfg)
    before = _q_stores(out)
    assert push(head) == 1 and not appended
    assert "t suite" in (tmp_path / "probe").read_text()  # the suite ran
    assert _q_stores(out) == before
    head = _q_config(out, git, cfg, Q_ARMED, "arm")
    killed = False
    try:
        push(head)
    except Killed:
        killed = True
    assert killed and appended == [True], appended
    assert [e["id"] for e in _q_ledger(out) if e.get("event") == "suppressed"] == [Q_ID]
    assert _q_stores(out) == before, set(_q_stores(out)) - set(before)


def _q_push(git, tmp_path, *args):
    from test_pre_push import _push
    state = tmp_path / "heal-state"
    r = _push(git, *args, env={**Q_ENV, "HEAL_STATE": str(state)})
    return r, r.stdout + r.stderr


def _q_probe(tmp_path) -> list[str]:
    from test_pre_push import _probe
    return _probe(tmp_path)


def _q_gate_stamps(out) -> dict:
    store = out / ".git/process-gates-ok"
    return {p.name: p.read_bytes() for p in store.iterdir() if not p.name.startswith(".")} if store.is_dir() else {}


Q_GATE = {"docs/process/gates.local.json": json.dumps({"probe": {"module": None, "command": ["tools/q_gate.py"]}}),
          "tools/q_gate.py": "import os\nopen(os.environ['PROBE'], 'a').write('g\\n')\n"}


def test_a_quarantined_red_pushes_and_leaves_no_reusable_green(render, tmp_path):
    """AC-5: a real branch push; the red comes only from a valid entry's untouched, opted-in
    (file, id), whose clean replay without it is green. It pushes, prints the ids and leaves
    nothing reusable; the gate stamp is untouched by the quarantine; a second push of the
    same head reuses it (a cacheable `command` gate: a real cache hit) and runs the tests
    again. The replay's duration is recorded once."""
    out, _bare, git, _state, cfg = _q_project(render, tmp_path, main_files=Q_GATE)
    _q_store(out, [_q_entry()])
    _q_config(out, git, cfg)
    before = _q_stores(out)
    r, said = _q_push(git, tmp_path, "origin", "feature")  # the base control: red, nothing stored
    assert r.returncode == 1 and "t suite" in _q_probe(tmp_path), said
    assert _q_stores(out) == before and not _q_ledger(out), said
    gates = _q_gate_stamps(out)
    _q_config(out, git, cfg, Q_ARMED, "arm")
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 0, said
    assert f"pre-push: no stamp — red only from quarantined tests: {Q_ID}" in said, said
    probe = _q_probe(tmp_path)
    assert probe.count("t suite") == 2 and "g" in probe, probe  # the gate, the first run and the replay
    assert _q_stores(out) == before, set(_q_stores(out)) - set(before)
    events = _q_ledger(out)
    assert [(e["event"], e.get("id"), e.get("issue")) for e in events] == \
        [("quarantine-replay", None, None), ("suppressed", Q_ID, "#7")], events
    assert events[0]["outcome"] == "clean" and events[0]["ids"] == 1 and events[0]["seconds"] >= 0, events
    # the gate stamp proves gates only: the gate runner's own rule writes it (as for a green
    # push), the suppressed test red neither writes nor removes one
    after = _q_gate_stamps(out)
    assert set(gates) < set(after), (gates, after)  # the armed head's gates were stamped
    r, said = _q_push(git, tmp_path, "origin", "HEAD:refs/heads/feature-again")
    probe = _q_probe(tmp_path)
    assert r.returncode == 0 and "t suite" in probe, said  # no test stamp: the tests run again
    assert "passed gates on this clean tree" in said and "g" not in probe, (probe, said)  # the gate cache hit
    assert "passed this push before" not in said and _q_stores(out) == before, said


def _q_refused(out, git, tmp_path, cfg, why: str, *, store=None, partial=False):
    """The base control (flag off: red, nothing stored), then armed: still red, the exact
    verdict line, no `suppressed` event and no reusable green."""
    _q_store(out, store or [_q_entry()])
    _q_config(out, git, cfg)
    before = _q_stores(out)
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 1 and "t suite" in _q_probe(tmp_path), said
    _q_config(out, git, cfg, Q_ARMED, "arm")
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 1 and "t suite" in _q_probe(tmp_path), said
    assert f"flakes: the quarantine suppresses nothing — {why}" in said, said
    assert ("pre-push: no stamp — red only" if partial else "red only from quarantined tests") not in said, said
    assert not [e for e in _q_ledger(out) if e.get("event") == "suppressed"], _q_ledger(out)
    assert _q_stores(out) == before
    return said


_Q_WRAPPER = """import os, subprocess, sys
from pathlib import Path
rc = subprocess.run([sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", *sys.argv[1:]]).returncode
state = Path(os.environ["HEAL_STATE"])
once = state / "CHECK_ONCE"
red = (state / "CHECK_RED").exists() or (once.exists() and (once.unlink() or True))
print("wrapper check: " + ("FAIL" if red else "ok"))
sys.exit(rc or (1 if red else 0))
"""
_Q_WRAPPED = {**Q_STACK, "runner": [sys.executable, "tools/run_q.py", "{paths}"]}
_Q_NOT_DIRECT = "the step is no direct pytest invocation (pytest, python -m pytest)"


def test_a_failing_wrapper_check_is_never_suppressed(render, tmp_path):
    """AC-6: the quarantined pytest failure plus a wrapper's own failing check — red."""
    out, _bare, git, state, cfg = _q_project(render, tmp_path, stacks={"app": _Q_WRAPPED},
                                             main_files={"tools/run_q.py": _Q_WRAPPER})
    (state / "CHECK_RED").write_text("x")
    _q_refused(out, git, tmp_path, cfg, _Q_NOT_DIRECT)


def test_a_wrapper_red_only_on_the_first_attempt_is_refused(render, tmp_path):
    """AC-6: the wrapper's check fails only on the first attempt; a replay would be green.
    The command is ambiguous, so the base ladder decides: red."""
    out, _bare, git, state, cfg = _q_project(render, tmp_path, stacks={"app": _Q_WRAPPED},
                                             main_files={"tools/run_q.py": _Q_WRAPPER})
    (state / "CHECK_ONCE").write_text("x")
    _q_store(out, [_q_entry()])
    _q_config(out, git, cfg, Q_ARMED, "arm")
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 1 and "wrapper check: FAIL" in said and not (state / "CHECK_ONCE").exists(), said
    assert f"flakes: the quarantine suppresses nothing — {_Q_NOT_DIRECT}" in said, said
    assert "flakes: no narrowed re-run" in said or "does not heal" in said, said  # the base ladder ran
    assert not [e for e in _q_ledger(out) if e.get("event") == "suppressed"]


_Q_NO_REPORT = """import os
import pytest

if os.environ.get("PROCESS_HEAL_IDS"):
    @pytest.hookimpl(tryfirst=True)
    def pytest_runtest_protocol(item, nextitem):
        return True if item.name == "test_ok" else None  # no report at all for test_ok
"""
_Q_FORCED_EXIT = """import os

if os.environ.get("PROCESS_HEAL_IDS"):
    def pytest_sessionfinish(session, exitstatus):
        session.exitstatus = 0  # exits 0 although a test failed


    def pytest_runtest_call(item):
        if item.name == "test_ok":
            raise AssertionError("red in the replay only")
"""


@pytest.mark.parametrize("conftest, why", [
    (_Q_NO_REPORT, "app_tests/test_q.py::test_ok did not pass in the replay (no report)"),
    (_Q_FORCED_EXIT, "the replay session is not green"),
], ids=["no-report", "failure"])
def test_an_incomplete_replay_suppresses_nothing(render, tmp_path, conftest, why):
    """AC-6: the replay exits 0, but a retained item has no report, or its session reports
    a failure."""
    out, _bare, git, _state, cfg = _q_project(render, tmp_path, main_files={"app_tests/conftest.py": conftest})
    said = _q_refused(out, git, tmp_path, cfg, why)
    assert "the command once more without them" in said, said  # the replay ran
    replays = [e for e in _q_ledger(out) if e.get("event") == "quarantine-replay"]
    assert [(e["outcome"], e["ids"]) for e in replays] == [("refused", 1)], replays  # its cost, once


_Q_X_TESTS = """import os
from pathlib import Path


def test_one():
    assert not (Path(os.environ["HEAL_STATE"]) / "RED_X").exists(), "red"
"""


def _q_two_rootdirs(render, tmp_path):
    stacks = {name: {"paths": [f"{name}/"], "tests": [f"{name}/tests/test_*.py"],
                     "runner": [*Q_STACK["runner"][:-1], "{paths}"],
                     "map": [{"from": f"{name}/*.py", "to": [f"{name}/tests"]}], "unmapped": "skip"}
              for name in ("a", "b")}
    files = {f"{n}/{rel}": text for n in ("a", "b")
             for rel, text in (("pytest.ini", "[pytest]\n"), ("tests/test_x.py", _Q_X_TESTS),
                               ("tests/test_ok.py", Q_TESTS.split("\n\n\ndef test_q")[0] + "\n"))}
    out, bare, git, state, cfg = _q_project(render, tmp_path, stacks=stacks, main_files=files, red=False)
    from test_pre_push import _write
    for n in ("a", "b"):
        _write(out, f"{n}/code.py", "x = 2\n")
    (state / "RED_X").write_text("x")
    return out, git, cfg


def test_a_bare_id_in_another_rootdir_is_never_suppressed(render, tmp_path):
    """AC-6: `tests/test_x.py::test_one` fails under the rootdirs `a/` and `b/`; the entry
    names `a/`'s file only. `a`'s step is suppressed, `b`'s stays red: the push is red and
    nothing is recorded."""
    out, git, cfg = _q_two_rootdirs(render, tmp_path)
    said = _q_refused(out, git, tmp_path, cfg,
                      "tests/test_x.py::test_one has no valid quarantine entry for its file",
                      store=[_q_entry("a/tests/test_x.py::test_one")], partial=True)
    assert "flakes: red only from quarantined tests: a/tests/test_x.py::test_one" in said, said  # a's step
    # r2 #5: a's replay ran and its cost stays recorded although b's red ends the push
    replays = [e for e in _q_ledger(out) if e.get("event") == "quarantine-replay"]
    assert [(e["unit"], e["outcome"]) for e in replays] == [("a", "clean")], replays


def _q_case(case, render, tmp_path):
    from test_pre_push import _write
    main = {}
    if case == "another-red":
        main["app_tests/test_q.py"] = Q_TESTS + "\n\ndef test_r():\n    assert 0, 'not quarantined'\n"
    if case == "unattributed":
        main["app_tests/test_teardown.py"] = (  # its failure is no test call's: a teardown error
            "import os\nfrom pathlib import Path\nimport pytest\n\n\n@pytest.fixture\ndef fx():\n    yield\n"
            "    assert not (Path(os.environ['HEAL_STATE']) / 'RED_Q').exists()\n\n\ndef test_t(fx):\n    pass\n")
    out, _bare, git, _state, cfg = _q_project(render, tmp_path, main_files=main)
    if case == "touched":
        _write(out, "app_tests/test_q.py", Q_TESTS + "\n# touched by the branch\n")
    if case == "no-sidecars":
        cfg = {**cfg, "red_ids": []}
    return out, git, cfg


@pytest.mark.parametrize("case, why", [
    ("another-red", "app_tests/test_q.py::test_r has no valid quarantine entry for its file"),
    ("touched", "app_tests/test_q.py::test_q is in a file the change touches"),
    ("unattributed", "the pytest session: a setup or teardown error"),
    ("no-sidecars", "no sidecars (the stack is not opted in with red_ids narrow, or the plugin cannot load)"),
])
def test_suppression_needs_every_failure_quarantined(render, tmp_path, case, why):
    """AC-6: a suppressed id beside another red, a touched file, an unattributed failure (a
    teardown error, no test call's), or no sidecars: the base ladder, red."""
    out, git, cfg = _q_case(case, render, tmp_path)
    _q_refused(out, git, tmp_path, cfg, why)


def _q_arm_if_known() -> dict:
    """[P] cases arm the flag only where it parses (on the base it is a ConfigError)."""
    import testing_config
    return Q_ARMED if "quarantine" in testing_config.CHECK_FLAGS else {}


def test_quarantine_is_ignored_outside_the_branch_push(render, tmp_path):
    """AC-7 [P]: armed, with a valid entry for the only red, the merge-class push, the
    `test_select` CLI (branch and merge class) each reach their suite and report red; no
    proof file is written and nothing is suppressed. `finish --tests` blocks on readiness
    before its suite in this fixture; `certifying_run` drops `quarantine` for any certifying
    or self-recording caller (finish, train), which the kill test's in-process run covers."""
    from test_pre_push import _env
    out, _bare, git, state, cfg = _q_project(render, tmp_path)
    _q_store(out, [_q_entry()])
    suite = f"{sys.executable} -m pytest -q -p no:cacheprovider app_tests"
    cfg = {**cfg, "merge_suite": suite, "red_ids": [*cfg["red_ids"], {"stage": "unit", "narrow": True}]}
    _q_config(out, git, cfg, _q_arm_if_known(), "arm")
    before = _q_stores(out)
    env = _env(tmp_path, {**Q_ENV, "HEAL_STATE": str(state)})
    said = {}
    from test_pre_push import _push
    r = _push(git, "origin", "HEAD:main", env={**Q_ENV, "HEAL_STATE": str(state), "PROCESS_MERGE_ROUTE": "finish"})
    said["merge-push"] = (r.returncode, r.stdout + r.stderr, _q_probe(tmp_path))
    for name, argv in (("select-branch", ["scripts/process/test_select.py", "run"]),
                       ("select-merge", ["scripts/process/test_select.py", "run", "--class", "merge", "--base", "main"])):
        r = subprocess.run([sys.executable, *argv], cwd=out, capture_output=True, text=True, env=env)
        said[name] = (r.returncode, r.stdout + r.stderr, _q_probe(tmp_path))
    for name, (rc, text, probe) in said.items():
        assert rc == 1 and "t suite" in probe, (name, rc, text[-3000:])
        assert "red only from quarantined tests" not in text and "quarantine:" not in text \
            and "flakes: quarantine" not in text and "suppress" not in text, (name, text[-3000:])
    assert not [e for e in _q_ledger(out) if e.get("event") == "suppressed"]
    assert _q_stores(out) == before, set(_q_stores(out)) - set(before)


def test_a_wrapper_named_pytest_is_never_suppressed(render, tmp_path):
    """Code review r1 #1: a project script named `pytest` runs one pytest session and a
    check that fails on the first attempt only; both exit 1 and the replay passes. The
    launcher is no pytest entry point: the base ladder decides, red."""
    wrapper = f"#!{sys.executable}\n" + _Q_WRAPPER
    stack = {**Q_STACK, "runner": ["tools/pytest", "{paths}"]}
    out, _bare, git, state, cfg = _q_project(render, tmp_path, stacks={"app": stack},
                                             main_files={"tools/pytest": wrapper}, exe=("tools/pytest",))
    _q_store(out, [_q_entry()])
    _q_config(out, git, cfg)
    r, said = _q_push(git, tmp_path, "origin", "feature")  # the base control: red
    assert r.returncode == 1 and "t suite" in _q_probe(tmp_path), said
    _q_config(out, git, cfg, Q_ARMED, "arm")
    before = _q_stores(out)
    (state / "CHECK_ONCE").write_text("x")
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 1 and "wrapper check: FAIL" in said and "t suite" in _q_probe(tmp_path), said
    assert "flakes: the quarantine suppresses nothing — the launcher tools/pytest is no pytest entry point" \
        in said, said
    assert not [e for e in _q_ledger(out) if e.get("event") == "suppressed"]
    assert _q_stores(out) == before


_Q_REVOKE = """import json
import os
from pathlib import Path


def test_revoke():
    flag = Path(os.environ["HEAL_STATE"]) / "REVOKE"
    if flag.exists():  # a steward drops the entry while the suite runs
        flag.unlink()
        (Path(__file__).resolve().parents[1] / ".git/process-quarantine.json").write_text(json.dumps({"entries": []}))
"""


def test_a_revoked_quarantine_cannot_finish_a_push(render, tmp_path):
    """Code review r1 #2: the entry is dropped while the suite runs. The hook's snapshot is
    stale; the store, re-read under its lock right before the accept, has no entry: red."""
    out, _bare, git, state, cfg = _q_project(render, tmp_path, main_files={"app_tests/test_revoke.py": _Q_REVOKE})
    _q_store(out, [_q_entry()])
    _q_config(out, git, cfg, Q_ARMED, "arm")
    before = _q_stores(out)
    (state / "REVOKE").write_text("x")
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 1 and "t suite" in _q_probe(tmp_path), said
    assert "the quarantine entry for app_tests/test_q.py::test_q changed during the run" in said, said
    assert "pre-push: no stamp — red only" not in said, said
    assert "flakes: red only from quarantined tests" in said and not (state / "REVOKE").exists(), said  # replayed
    assert not [e for e in _q_ledger(out) if e.get("event") == "suppressed"], _q_ledger(out)
    assert _q_stores(out) == before


def test_quarantine_refuses_a_touched_symlink_target(render, tmp_path):
    """Code review r1 #4: pytest collects `app_tests/test_q.py`, a link to `q_body.py`; the
    branch edits the link's target. An id reached through a link is never suppressed."""
    out, _bare, git, _state, cfg = _q_project(render, tmp_path, main_files={"app_tests/q_body.py": Q_TESTS})
    git("checkout", "-q", "main")
    (out / "app_tests/test_q.py").unlink()
    (out / "app_tests/test_q.py").symlink_to("q_body.py")
    git("add", "-A")
    git("commit", "-qm", "the link")
    git("push", "-q", "--no-verify", "origin", "main")
    git("checkout", "-q", "feature")
    git("rebase", "-q", "main")
    from test_pre_push import _write
    _write(out, "app_tests/q_body.py", Q_TESTS + "\n# the branch edits the target\n")
    _q_refused(out, git, tmp_path, cfg, "app_tests/test_q.py::test_q is reached through a link")


Q_RED_TESTS = """import os


def test_ok():
    with open(os.environ.get("PROBE") or {probe!r}, "a") as fh:
        fh.write("t suite\\n")


def test_q():
    assert 0, "quarantined red"
"""


def _q_marker_files(out, probe) -> str:
    """The suite red only from `Q_ID`, armed; `t suite` in the probe marks that it ran."""
    files = {"pytest.ini": "[pytest]\n", "app_tests/test_q.py": Q_RED_TESTS.format(probe=str(probe))}
    for rel, text in files.items():
        (out / rel).parent.mkdir(parents=True, exist_ok=True)
        (out / rel).write_text(text)
    suite = f"{sys.executable} -m pytest -q -p no:cacheprovider app_tests"
    cfg = {"merge_suite": suite, "stacks": {"app": Q_STACK},
           "red_ids": [{"stack": "app", "narrow": True}, {"stage": "unit", "narrow": True}]}
    (out / "docs/process/testing.local.json").write_text(json.dumps({**cfg, **_q_arm_if_known()}))
    return suite


def _q_marker_repo(render, tmp_path, name):
    """A rendered project (no hooks) on main, with a valid entry for `Q_ID`."""
    out = render(tmp_path / name, {"project_name": "d", "modules": {}})
    probe = tmp_path / "probe"
    suite = _q_marker_files(out, probe)
    _repo(out)
    _q_store(out, [_q_entry(**{"from": "elsewhere"})])
    return out, suite, probe


def _q_ignored(text, out):
    assert "red only from quarantined tests" not in text and "quarantine:" not in text \
        and "flakes: quarantine" not in text and "suppress" not in text, text[-3000:]
    assert not [e for e in _q_ledger(out) if e.get("event") in ("suppressed", "quarantine-replay")]


def test_finish_ignores_the_quarantine(render, tmp_path):
    """AC-7 [P] (code review r1 #6): armed, a valid entry for the only red: `finish --apply
    --tests` reaches the merge suite (marker), stays red and writes no certificate."""
    from test_finish import _repo_with_origin
    out, _bare = _repo_with_origin(render, tmp_path)  # on `feature`, its plan active
    probe = tmp_path / "probe"
    _q_marker_files(out, probe)
    for args in (["add", "-A"], ["commit", "-qm", "quarantine fixtures"], ["push", "-q", "--no-verify"]):
        subprocess.run(["git", "-C", str(out), *args], check=True)
    _q_store(out, [_q_entry(**{"from": "elsewhere"})])
    before = _q_stores(out)
    r = subprocess.run([sys.executable, str(out / "scripts/process/finish.py"), "--apply", "--tests", "."],
                       cwd=out, capture_output=True, text=True, env={**os.environ, **Q_ENV, "PROBE": str(probe)})
    text = r.stdout + r.stderr
    assert r.returncode != 0 and probe.exists() and "t suite" in probe.read_text(), text[-3000:]
    _q_ignored(text, out)
    assert _q_stores(out) == before


def test_the_train_ignores_the_quarantine(render, tmp_path):
    """AC-7 [P] (code review r1 #6): armed, a valid entry for the only red: the train runs
    its suite (marker) and the integration branch is red; nothing is suppressed."""
    out, suite, probe = _q_marker_repo(render, tmp_path, "train")
    _branch(out, "alpha", {"src/a.py": "a\n"})
    before = _q_stores(out)
    r = subprocess.run([sys.executable, str(out / "scripts/process/train.py"), "run", "--force", "--suite", suite],
                       cwd=out, capture_output=True, text=True, env={**os.environ, **Q_ENV, "PROBE": str(probe)})
    text = r.stdout + r.stderr
    assert r.returncode == 1 and "t suite" in probe.read_text(), text[-3000:]
    assert "integration branch itself is red" in r.stderr, text[-3000:]
    _q_ignored(text, out)
    assert _q_stores(out) == before


def test_relative_path_wrapper_is_never_suppressed(render, tmp_path):
    """Code review r2 #1: `PATH` starts with the relative entry `tools`; the stack runs in
    `sub/`. From the hook's directory `tools/pytest` is a genuine entry point, from the
    child's it is a wrapper whose check fails on the first attempt only. An ambiguous
    lookup is no direct pytest: the base ladder decides, red."""
    genuine = (Path(sys.executable).parent / "pytest").read_text()
    wrapper = f"#!{sys.executable}\n" + _Q_WRAPPER
    stack = {"paths": ["sub/app/"], "cwd": "sub", "runner": ["pytest", "-q", "-p", "no:cacheprovider", "{paths}"],
             "tests": ["sub/app_tests/test_*.py"], "map": [{"from": "sub/app/*.py", "to": ["sub/app_tests"]}],
             "unmapped": "skip"}
    files = {"tools/pytest": genuine, "sub/tools/pytest": wrapper, "sub/pytest.ini": "[pytest]\n",
             "sub/app_tests/test_q.py": Q_TESTS, "sub/app/code.py": "x = 1\n"}
    out, _bare, git, state, cfg = _q_project(render, tmp_path, stacks={"app": stack}, main_files=files,
                                             exe=("tools/pytest", "sub/tools/pytest"))
    from test_pre_push import _push, _write
    _write(out, "sub/app/code.py", "x = 2\n")
    git("commit", "-qam", "the stack's change")
    tid = "sub/app_tests/test_q.py::test_q"
    _q_store(out, [_q_entry(tid)])
    _q_config(out, git, cfg, Q_ARMED, "arm")
    before = _q_stores(out)
    (state / "CHECK_ONCE").write_text("x")
    env = {**Q_ENV, "HEAL_STATE": str(state), "PATH": "tools" + os.pathsep + os.environ["PATH"]}
    r = _push(git, "origin", "feature", env=env)
    said = r.stdout + r.stderr
    assert r.returncode == 1 and "wrapper check: FAIL" in said and "t suite" in _q_probe(tmp_path), said
    assert "flakes: the quarantine suppresses nothing — the launcher pytest is looked up through a relative " \
        "PATH entry" in said, said
    assert not [e for e in _q_ledger(out) if e.get("event") == "suppressed"]
    assert _q_stores(out) == before


_Q_FLAKY = """import os
from pathlib import Path


def test_ok():
    with open(os.environ["PROBE"], "a") as fh:
        fh.write("t suite\\n")


def test_q():
    once = Path(os.environ["HEAL_STATE"]) / "RED_ONCE"
    if once.exists():
        once.unlink()
        raise AssertionError("red on the first attempt only")
"""


def test_revocation_preserves_the_base_heal(render, tmp_path):
    """Code review r2 #2: the quarantined test fails once, and its entry is dropped while
    the suite runs. The accept refuses the suppression; the step then takes the base retry
    ladder on its first attempt's evidence, whose narrowed re-run heals it — as on the base."""
    out, _bare, git, state, cfg = _q_project(render, tmp_path, red=False,
                                             main_files={"app_tests/test_q.py": _Q_FLAKY,
                                                         "app_tests/test_revoke.py": _Q_REVOKE})
    _q_store(out, [_q_entry()])
    _q_config(out, git, cfg, Q_ARMED, "arm")
    (state / "RED_ONCE").write_text("x")
    (state / "REVOKE").write_text("x")
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert not (state / "RED_ONCE").exists() and not (state / "REVOKE").exists(), said
    assert "the quarantine entry for app_tests/test_q.py::test_q changed during the run" in said, said
    assert "the base retry ladder decides" in said, said
    assert r.returncode == 0, said  # the base ladder's heal
    events = _q_ledger(out)
    assert [e["id"] for e in events if e.get("event") == "healed"] == [Q_ID], events
    assert not [e for e in events if e.get("event") == "suppressed"], events
    assert "red only from quarantined tests: app_tests" not in said.split("changed during the run")[-1], said


def test_revocation_preserves_the_base_heal_across_stacks(render, tmp_path):
    """Code review r3 #2: stack `a`'s quarantined test fails once and its entry is dropped
    while the suite runs; stack `b` runs after it (and clears the run folder's heal folders).
    The accept refuses the suppression, and `a`'s base retry ladder still finds its
    first-attempt evidence: the narrowed re-run heals it, exit 0 — as with the flag off."""
    stacks = {name: {"paths": [f"{name}/"], "tests": [f"{name}/tests/test_*.py"],
                     "runner": [*Q_STACK["runner"][:-1], "{paths}"],
                     "map": [{"from": f"{name}/*.py", "to": [f"{name}/tests"]}], "unmapped": "skip"}
              for name in ("a", "b")}
    flaky = _Q_FLAKY.replace("def test_q", "def test_one")
    files = {"a/pytest.ini": "[pytest]\n", "b/pytest.ini": "[pytest]\n", "a/tests/test_x.py": flaky,
             "a/tests/test_revoke.py": _Q_REVOKE.replace("parents[1]", "parents[2]"),
             "b/tests/test_ok.py": Q_TESTS.split("\n\n\ndef test_q")[0] + "\n"}
    out, _bare, git, state, cfg = _q_project(render, tmp_path, stacks=stacks, main_files=files, red=False)
    from test_pre_push import _write
    for n in ("a", "b"):
        _write(out, f"{n}/code.py", "x = 2\n")
    git("add", "-A")
    git("commit", "-qm", "both stacks change")
    tid = "a/tests/test_x.py::test_one"
    _q_store(out, [_q_entry(tid)])
    _q_config(out, git, cfg)  # the base control: flags off, a's red heals, the push goes on
    (state / "RED_ONCE").write_text("x")
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert r.returncode == 0 and not (state / "RED_ONCE").exists(), said
    healed = "tests/test_x.py::test_one"  # the ledger keeps the session's own id
    assert [e["id"] for e in _q_ledger(out) if e.get("event") == "healed"] == [healed], said
    (out / ".git/process-flakes.jsonl").unlink()  # a recent heal would make the next one run whole
    _q_store(out, [_q_entry(tid)])
    _q_config(out, git, cfg, Q_ARMED, "arm")
    (state / "RED_ONCE").write_text("x")
    (state / "REVOKE").write_text("x")
    r, said = _q_push(git, tmp_path, "origin", "feature")
    assert not (state / "RED_ONCE").exists() and not (state / "REVOKE").exists(), said
    assert f"the quarantine entry for {tid} changed during the run" in said, said
    assert "the base retry ladder decides" in said, said
    assert r.returncode == 0, said  # a's own ladder healed it after b's step
    assert [e["id"] for e in _q_ledger(out) if e.get("event") == "healed"] == [healed], said
    assert not [e for e in _q_ledger(out) if e.get("event") == "suppressed"]
    assert not (out / ".git" / flakes_held()).exists() or not any((out / ".git" / flakes_held()).iterdir())


def flakes_held() -> str:
    import flakes
    return getattr(flakes, "QUARANTINE_HELD", "process-quarantine-held")
