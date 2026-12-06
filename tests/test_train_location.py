"""Train checkout, shared ledger and reserved paths (#509, #517)."""

import json
import os
import shutil
import subprocess
import sys

import pytest

from test_train import (
    _branch,
    _candidate,
    _commit_config,
    _git,
    _head_pass,
    _load_train,
    _phases,
    _repo,
    _report,
    _run_in_process,
    _train,
    _with_origin,
)

CONFIG = "docs/process/testing.local.json"
RUN = ("run", "--force", "--push", "--suite", "true")


def _script(script_root, cwd, name, *args, env=None):
    return subprocess.run([sys.executable, str(script_root / f"scripts/process/{name}.py"), *args],
                          cwd=cwd, env=env, capture_output=True, text=True)


@pytest.fixture
def checkout(render, tmp_path):
    out = render(tmp_path / "main checkout", {"project_name": "d", "modules": {}})
    (out / "src").mkdir(exist_ok=True)
    (out / "src/base.py").write_text("base = True\n")
    _repo(out)
    return out


def _ready(out, tmp_path):
    _branch(out, "alpha", {"src/a.py": "a\n"})
    return _with_origin(out, tmp_path)


def _home(out, lock=None):
    path = out.with_name("train home")
    _git(out, "switch", "-q", "--detach")
    _git(out, "worktree", "add", "-q", str(path), "main")
    if lock is not None:
        _git(out, "worktree", "lock", *lock, str(path))
    return path


def _sha(out, ref="HEAD"):
    return _git(out, "rev-parse", ref).stdout.strip()


def _state(out, origin):
    common = out / _git(out, "rev-parse", "--git-common-dir").stdout.strip()
    state = {}
    for rel in ("process-tower/reports.jsonl", "process-train/phases.jsonl", "process-train/last-hold.txt"):
        path = common / rel
        state[rel] = path.read_bytes() if path.exists() else None
    state["train refs"] = _git(out, "for-each-ref", "refs/heads/train/").stdout
    state["local main"] = _sha(out, "main")
    state["origin main"] = _sha(origin, "main")
    return state


def _unfetched_branch(checkout):
    _git(checkout, "push", "-q", "origin", "main:refs/heads/unfetched")
    _git(checkout, "update-ref", "-d", "refs/remotes/origin/unfetched")


def _assert_unfetched(checkout):
    assert not _git(checkout, "for-each-ref", "refs/remotes/origin/unfetched").stdout


def _assert_refused(result, message):
    assert result.returncode == 2, result.stdout + result.stderr
    assert message in result.stderr, result.stderr
    assert "departing" not in result.stdout
    assert "cleaned up" not in result.stderr


def test_reports_written_in_main_checkout_board_and_hold_in_the_home(checkout, tmp_path):
    """AC-1 / #517: the two checkouts share approvals and holds."""
    _branch(checkout, "issue-7", {"specs/7-x/plan.md": "# 7-x\n\ntier: 2\nissue: #7\n",
                                "src/worker.py": "x = 1\n"}, archive=False, reviewed=False)
    _git(checkout, "switch", "-q", "issue-7")
    journal = checkout / ".process-work/journal/review.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(_head_pass(checkout, "7-x", _sha(checkout)))
    _git(checkout, "add", "-f", str(journal))
    _git(checkout, "commit", "-qm", "test: attest worker")
    _git(checkout, "switch", "-q", "main")
    _branch(checkout, "held", {"src/held.py": "held = True\n"})
    origin = _with_origin(checkout, tmp_path)
    home = _home(checkout, ("--reason", "train home"))
    wip = checkout / "wip.txt"
    wip.write_text("owner's work\n")
    before = (_sha(checkout), _git(checkout, "status", "--porcelain").stdout, wip.read_bytes())
    spec_tip, held_tip = _sha(checkout, "issue-7"), _sha(checkout, "held")

    c = _candidate(home, "issue-7")
    assert not c["eligible"] and _load_train(home).NOT_FINISHED in c["reasons"], c
    _report(checkout, "issue-7")
    _report(checkout, "held", None, "blocked", note="steward hold")
    c = _candidate(home, "issue-7")
    assert c["eligible"] and "worker report review-pass" in str(c), c
    c = _candidate(home, "held")
    assert not c["eligible"] and "steward hold" in str(c), c

    result = _train(home, *RUN)
    assert result.returncode == 0, result.stdout + result.stderr
    assert _sha(home) == _sha(origin, "main")
    assert _git(home, "merge-base", spec_tip, "main").stdout.strip() == spec_tip
    assert _git(home, "merge-base", held_tip, "main").stdout.strip() != held_tip
    assert (_sha(checkout), _git(checkout, "status", "--porcelain").stdout, wip.read_bytes()) == before


@pytest.mark.parametrize("dry_run", [False, True])
def test_unlocked_home_refuses_before_planning(checkout, dry_run, monkeypatch, capsys):
    """AC-2: no entry into planning, stay, locking or builds."""
    home = _home(checkout)
    train = _load_train(home)

    def unexpected(*args, **kwargs):
        pytest.fail("the unlocked home got past the location check")

    for name in ("plan", "_TrainLock", "_stay", "build_train"):
        monkeypatch.setattr(train, name, unexpected)
    assert _run_in_process(train, home, dry_run=dry_run) == 2
    assert "git worktree lock" in capsys.readouterr().err


def test_unlocked_home_leaves_no_trace_and_departs_after_lock(checkout, tmp_path):
    """AC-2: even an unfetched origin ref and an existing hold log stay put."""
    origin = _ready(checkout, tmp_path)
    _unfetched_branch(checkout)
    home = _home(checkout)
    train = _load_train(home)
    last_hold = train._train_dir(home) / "last-hold.txt"
    last_hold.write_text("previous hold\n")
    before = _state(home, origin)

    _assert_refused(_train(home, *RUN), "git worktree lock")
    _assert_unfetched(home)
    assert _state(home, origin) == before
    assert not train._train_worktree(home).exists()

    _git(checkout, "worktree", "lock", str(home))
    result = _train(home, *RUN)
    assert result.returncode == 0 and "departing with alpha" in result.stdout, result.stdout + result.stderr


@pytest.mark.parametrize("separate", [False, True])
def test_declared_main_worktree_refuses_real_and_dry_run(checkout, tmp_path, separate):
    """AC-3: HEAD opts in for the main checkout and a second clone."""
    _commit_config(checkout, {"train_worktree": True})
    origin = _ready(checkout, tmp_path)
    root = checkout
    if separate:
        root = tmp_path / "second clone"
        _git(tmp_path, "clone", "-q", str(origin), str(root))
    _unfetched_branch(root)
    train = _load_train(root)
    before = _state(root, origin)

    for args in (RUN, ("run", "--dry-run", "--force")):
        result = _train(root, *args)
        _assert_refused(result, "#509")
        assert "train_worktree" in result.stderr
        _assert_unfetched(root)
        assert _state(root, origin) == before
        assert not train._train_worktree(root).exists()

    if not separate:
        home = _home(root, ())
        result = _train(home, *RUN)
        assert result.returncode == 0 and "departing with alpha" in result.stdout, result.stdout + result.stderr


@pytest.mark.parametrize("config", [None, {"train_worktree": False}], ids=["absent", "false"])
def test_inactive_declaration_allows_main_checkout(checkout, tmp_path, config):
    """AC-4."""
    _commit_config(checkout, config)
    _ready(checkout, tmp_path)
    result = _train(checkout, *RUN)
    assert result.returncode == 0 and "departing with alpha" in result.stdout, result.stdout + result.stderr


@pytest.mark.parametrize("value", ["true", 1, None])
def test_working_config_rejects_non_boolean_declaration(checkout, value):
    """AC-5."""
    (checkout / CONFIG).write_text(json.dumps({"train_worktree": value}))
    _assert_refused(_train(checkout, *RUN), "train_worktree must be true or false")


def test_declaration_does_not_change_config_projection_or_drift_keys(checkout):
    """AC-5: the push stamp and train config drift use the existing projections."""
    train = _load_train(checkout)
    import testing_config

    config = {"merge_suite": "make test-merge", "certificate_env": ["TZ"]}
    expected = testing_config.parse(config)
    for value in (True, False):
        assert testing_config.parse({**config, "train_worktree": value}) == expected
    assert "train_worktree" not in train.train_config_keys()


def test_detached_main_checkout_keeps_tower_and_worker_start_available(checkout, tmp_path):
    """AC-6."""
    origin = _with_origin(checkout, tmp_path)
    home = _home(checkout, ())
    result = _script(checkout, checkout, "tower", "--json")
    assert result.returncode == 0, result.stderr
    assert str(home) in result.stdout and str(checkout) in result.stdout

    train = _load_train(checkout)
    import dispatch

    worker = dispatch.ensure_worktree(checkout, "7-x")
    assert _sha(worker) == _sha(origin, "main")
    assert train._train_dir(home) == train._train_dir(checkout)


@pytest.mark.parametrize("query,output", [
    ("--is-inside-work-tree", "false"),
    ("--is-inside-work-tree", None),
    ("--absolute-git-dir", ""),
    ("--absolute-git-dir", None),
    ("--git-common-dir", ""),
    ("--git-common-dir", None),
])
def test_location_refuses_when_git_cannot_identify_the_checkout(checkout, monkeypatch, query, output):
    """AC-7: fail closed on empty or failed Git identification."""
    train = _load_train(checkout)
    git = train._git
    git_bytes = train._git_bytes

    def fake_git(root, *args, **kwargs):
        if args == ("rev-parse", query):
            return subprocess.CompletedProcess(args, int(output is None), output or "", "")
        return git(root, *args, **kwargs)

    def fake_bytes(root, *args):
        if args == ("rev-parse", query):
            return None if output is None else (output + "\n").encode()
        return git_bytes(root, *args)

    monkeypatch.setattr(train, "_git", fake_git)
    monkeypatch.setattr(train, "_git_bytes", fake_bytes)
    assert isinstance(train._train_location(checkout), str)


@pytest.mark.parametrize("listing", [None, b"", b"worktree /elsewhere\0locked\0\0"])
def test_location_refuses_missing_lock_listing(checkout, monkeypatch, listing):
    """AC-7: a failed list or unlisted linked root cannot prove its lock."""
    home = _home(checkout, ())
    train = _load_train(home)
    git = train._git_bytes

    def fake_git(root, *args):
        if args == ("worktree", "list", "--porcelain", "-z"):
            return listing
        return git(root, *args)

    monkeypatch.setattr(train, "_git_bytes", fake_git)
    assert isinstance(train._train_location(home), str)


def test_location_refuses_malformed_stanza_after_locked_home(checkout, monkeypatch):
    """AC-7: a matching lock does not make an invalid listing trustworthy."""
    home = _home(checkout, ())
    train = _load_train(home)
    git_bytes = train._git_bytes

    def malformed_listing(root, *args):
        output = git_bytes(root, *args)
        if args == ("worktree", "list", "--porcelain", "-z"):
            return output + b"invalid stanza\0\0"
        return output

    monkeypatch.setattr(train, "_git_bytes", malformed_listing)
    assert "cannot verify the train home's worktree registration" in (train._train_location(home) or "")


@pytest.mark.parametrize("lock", [None, (), ("--reason", "train home")])
def test_location_reads_git_lock_with_or_without_reason(checkout, lock):
    """AC-7."""
    home = _home(checkout, lock)
    refusal = _load_train(home)._train_location(home)
    if lock is None:
        assert "git worktree lock" in refusal
    else:
        assert refusal is None


@pytest.mark.parametrize("command", ["ls-tree", "cat-file"])
def test_declaration_refuses_failed_git_read(checkout, monkeypatch, command):
    """AC-7."""
    _commit_config(checkout, {"train_worktree": True})
    train = _load_train(checkout)
    git = train._git_bytes
    monkeypatch.setattr(train, "_git_bytes", lambda root, *args: None if args[0] == command else git(root, *args))
    assert CONFIG in train._declared(checkout)


@pytest.mark.parametrize("blob", [b"\xff", b"{", b"[]", b'{"train_worktree":null}',
                                  b'{"train_worktree":"true"}', b'{"train_worktree":1}',
                                  b'{"train_worktree":true,"other":NaN}'])
def test_declaration_refuses_malformed_committed_file(checkout, blob):
    """AC-7."""
    path = checkout / CONFIG
    path.write_bytes(blob)
    _git(checkout, "add", "-f", str(path))
    _git(checkout, "commit", "-qm", "test: malformed declaration")
    assert CONFIG in _load_train(checkout)._declared(checkout)


@pytest.mark.parametrize("entry", ["tree", "gitlink", "symlink"])
def test_declaration_requires_a_regular_committed_file(checkout, entry):
    """AC-7: even a symlink blob whose target text is valid JSON is refused."""
    path = checkout / CONFIG
    path.unlink(missing_ok=True)
    _git(checkout, "add", "-u")
    if entry == "tree":
        path.mkdir()
        (path / "nested").touch()
        _git(checkout, "add", "-f", str(path))
    elif entry == "gitlink":
        _git(checkout, "update-index", "--add", "--cacheinfo", f"160000,{_sha(checkout)},{CONFIG}")
    else:
        path.symlink_to('{"train_worktree":true}')
        _git(checkout, "add", "-f", str(path))
    _git(checkout, "commit", "-qm", "test: non-regular declaration")
    assert CONFIG in _load_train(checkout)._declared(checkout)


@pytest.mark.parametrize("config,executable,declared", [
    (None, False, False),
    ({"unknown_setting": True}, False, False),
    ({"train_worktree": False}, False, False),
    ({"train_worktree": True}, False, True),
    ({"train_worktree": True}, True, True),
])
def test_declaration_reads_only_its_key_from_regular_blobs(checkout, config, executable, declared):
    """AC-7."""
    _commit_config(checkout, config)
    if executable:
        _git(checkout, "update-index", "--chmod=+x", CONFIG)
        _git(checkout, "commit", "-qm", "test: executable config")
    assert _load_train(checkout)._declared(checkout) is declared


@pytest.mark.parametrize("shape", ["symlink cwd", "nested root"])
def test_linked_home_uses_canonical_root(checkout, tmp_path, shape):
    """AC-8."""
    _ready(checkout, tmp_path)
    home = _home(checkout, ("--reason", "train home"))
    if shape == "symlink cwd":
        alias = tmp_path / "alias"
        alias.symlink_to(home, target_is_directory=True)
        result = _script(home, alias, "train", *RUN)
    else:
        result = _train(home, *RUN, "--root", f"{home / 'src'}/")
    assert result.returncode == 0 and "departing with alpha" in result.stdout, result.stdout + result.stderr


def test_separate_git_dir_is_a_main_worktree(checkout, tmp_path):
    """AC-8."""
    _commit_config(checkout, {"train_worktree": True})
    origin = _ready(checkout, tmp_path)
    root = tmp_path / "separate checkout"
    _git(tmp_path, "clone", "-q", "--separate-git-dir", str(tmp_path / "git metadata "), str(origin), str(root))
    _assert_refused(_train(root, *RUN), "#509")


@pytest.mark.parametrize("declared", [False, True])
@pytest.mark.parametrize("shape", ["bare", "git dir"])
def test_run_refuses_non_working_tree_before_fetch(checkout, tmp_path, declared, shape):
    """AC-8."""
    if declared:
        _commit_config(checkout, {"train_worktree": True})
    origin = _ready(checkout, tmp_path)
    _unfetched_branch(checkout)
    root = checkout / ".git"
    if shape == "bare":
        root = tmp_path / "bare.git"
        _git(tmp_path, "clone", "-q", "--bare", str(origin), str(root))
    before = _state(checkout, origin)
    refs = _git(root, "for-each-ref").stdout
    _assert_refused(_train(checkout, *RUN, "--root", str(root)), "not a working tree")
    _assert_unfetched(checkout)
    assert _git(root, "for-each-ref").stdout == refs
    assert _state(checkout, origin) == before
    assert not root.with_name(root.name + "-train").exists()


def test_tidy_keeps_the_locked_home(checkout, tmp_path):
    """AC-9."""
    _with_origin(checkout, tmp_path)
    home = _home(checkout, ("--reason", "train home"))
    _load_train(checkout)
    import dispatch

    keep = {wt["path"]: reason for wt, reason in dispatch.merged_worktrees(checkout, "origin/main")}
    assert keep[home.resolve()] == "locked (`git worktree lock`)"
    result = _script(checkout, checkout, "tidy", "--apply")
    assert result.returncode == 0, result.stdout + result.stderr
    assert home.is_dir()


def test_train_doc_covers_checkout_and_supervised_migration(checkout):
    """AC-10 and L-K4/L-K5/L-K8."""
    doc = (checkout / "docs/process/train.md").read_text(encoding="utf-8")
    _, heading, section = doc.partition("## Where the train runs\n")
    assert heading
    location = section.split("\n## ", 1)[0]
    for term in ("train_worktree", "git worktree lock", "separate clone", "max_worktrees",
                 "red ledger", "<root>-train", "<root>-train-preboard", "exit 2"):
        assert term in location
    for term in ("tower.train_holds", "--git-common-dir", "pre-push hook", "os.path.lexists",
                 "--dry-run", "planning", "re-enable"):
        assert term in section
    assert "then leaves that worktree alone and skips" not in doc
    assert "The root worktree's red ledger" in doc
    assert "The clone's red ledger" not in doc


@pytest.mark.parametrize("hidden", ["sparse", "skip-worktree", "malformed"])
def test_committed_location_is_checked_when_the_working_file_is_hidden(checkout, tmp_path, hidden):
    """AC-12: the guard sees HEAD in a clean sparse or skip-worktree checkout."""
    _commit_config(checkout, {"train_worktree": True})
    if hidden == "malformed":
        (checkout / CONFIG).write_text("{")
        _git(checkout, "commit", "-qam", "test: malformed committed config")
    origin = _ready(checkout, tmp_path)
    root = tmp_path / "second clone"
    _git(tmp_path, "clone", "-q", str(origin), str(root))
    _unfetched_branch(root)
    if hidden == "sparse":
        _git(root, "sparse-checkout", "set", "scripts", "src")
    else:
        _git(root, "update-index", "--skip-worktree", CONFIG)
        (root / CONFIG).unlink()
    assert not (root / CONFIG).exists()
    assert not _git(root, "status", "--porcelain").stdout
    before = _state(root, origin)
    _assert_refused(_train(root, *RUN), "cannot read the train declaration" if hidden == "malformed" else "#509")
    _assert_unfetched(root)
    assert _state(root, origin) == before


def _occupant(root, path, shape):
    if shape == "stale train registration":
        _git(root, "worktree", "add", "-qb", "train/stale", str(path), "main")
        shutil.rmtree(path)
    if shape in ("independent clone", "stale train registration"):
        _git(root, "clone", "-q", "--no-local", str(root), str(path))
    elif shape == "foreign worktree":
        _git(root, "worktree", "add", "-qb", "foreign", str(path), "main")
    elif shape == "detached worktree":
        _git(root, "worktree", "add", "-q", "--detach", str(path), "main")
    elif shape == "file":
        path.write_text("sentinel\n")
        return path
    elif shape == "dangling symlink":
        path.symlink_to(path.with_name("absent"))
        return None
    elif shape == "worktree symlink":
        other = path.with_name("actual worktree")
        _git(root, "worktree", "add", "-qb", "train/actual", str(other), "main")
        path.symlink_to(other, target_is_directory=True)
    elif shape == "unregistered directory":
        path.mkdir()
    elif shape == "mismatched gitfile":
        _git(root, "worktree", "add", "-qb", "train/stale", str(path), "main")
        other = path.with_name("actual worktree")
        _git(root, "worktree", "add", "-qb", "train/actual", str(other), "main")
        (path / ".git").write_bytes((other / ".git").read_bytes())
    sentinel = path / "sentinel"
    sentinel.write_text("sentinel\n")
    return sentinel


@pytest.mark.parametrize("shape", ["independent clone", "foreign worktree", "detached worktree",
                                  "stale train registration", "file", "dangling symlink",
                                  "worktree symlink", "unregistered directory", "mismatched gitfile"])
def test_foreign_staging_occupant_refuses_before_batch(checkout, tmp_path, shape):
    """AC-13 / L-K3."""
    origin = _ready(checkout, tmp_path)
    path = checkout.with_name(checkout.name + "-train")
    sentinel = _occupant(checkout, path, shape)
    link = path.readlink() if path.is_symlink() else None
    before = _state(checkout, origin)
    registry = _git(checkout, "worktree", "list", "--porcelain").stdout
    _assert_refused(_train(checkout, *RUN),
                    f"refusing to remove non-train worktree {path}")
    if link is not None:
        assert path.readlink() == link
    if sentinel is not None:
        assert sentinel.read_text() == "sentinel\n"
    assert _git(checkout, "worktree", "list", "--porcelain").stdout == registry
    assert _state(checkout, origin) == before


def test_preboard_collision_cannot_board_an_unchecked_red_candidate(checkout, tmp_path):
    """AC-13 / L-K3: the configured check would reject alpha, with no merge suite."""
    ran = tmp_path / "preboard ran"
    _commit_config(checkout, {"preboard": ["sh", "-c", 'touch "$1"; test ! -f src/a.py', "_", str(ran)]})
    origin = _ready(checkout, tmp_path)
    path = checkout.with_name(checkout.name + "-train-preboard")
    sentinel = _occupant(checkout, path, "foreign worktree")
    before = _state(checkout, origin)
    _assert_refused(_train(checkout, "run", "--force", "--push"),
                    f"refusing to remove non-train worktree {path}")
    assert sentinel.read_text() == "sentinel\n"
    assert not ran.exists()
    assert _state(checkout, origin) == before


@pytest.mark.parametrize(("path_kind", "branch", "locked"), [
    ("preboard", "foreign", True),
    ("preboard", "train/stale", True),
    ("preboard", "foreign", False),
    ("staging", "train/stale", False),
    ("staging", "foreign", True),
])
def test_missing_registered_worktree_refuses_before_batch(checkout, tmp_path, path_kind, branch, locked):
    """AC-13 / L-K3 / L-K7: a missing directory can still have a Git registration."""
    preboard_ran = tmp_path / "preboard ran"
    if path_kind == "preboard" or locked:
        _commit_config(checkout, {
            "preboard": ["sh", "-c", 'touch "$1"; test ! -f src/a.py', "_", str(preboard_ran)],
        })
    origin = _ready(checkout, tmp_path)
    train = _load_train(checkout)
    path = (train._preboard_worktree(checkout) if path_kind == "preboard"
            else train._train_worktree(checkout))
    _git(checkout, "worktree", "add", "-qb", branch, str(path), "main")
    if locked:
        _git(checkout, "worktree", "lock", str(path))
    shutil.rmtree(path)
    before = _state(checkout, origin)
    registry = _git(checkout, "worktree", "list", "--porcelain", "-z").stdout

    _assert_refused(_train(checkout, "run", "--force", "--push"),
                    f"refusing to remove non-train worktree {path}")
    assert not path.exists()
    assert not preboard_ran.exists()
    assert _git(checkout, "worktree", "list", "--porcelain", "-z").stdout == registry
    assert _state(checkout, origin) == before


@pytest.mark.parametrize("listing", [
    None,
    b"",
    b"\0\0",
    b"invalid stanza\0\0",
    b"worktree relative/path\0locked\0\0",
    b"worktree /elsewhere\0\0",
    b"worktree /elsewhere\0locked\0",
])
def test_missing_path_refuses_on_unavailable_worktree_listing(checkout, monkeypatch, capsys, listing):
    """AC-7 / AC-13: a failed or malformed listing cannot establish that the path is free."""
    train = _load_train(checkout)
    git_bytes = train._git_bytes

    def failed_listing(root, *args):
        if args == ("worktree", "list", "--porcelain", "-z"):
            return listing
        return git_bytes(root, *args)

    monkeypatch.setattr(train, "_git_bytes", failed_listing)
    path = train._train_worktree(checkout)
    assert not train._clear_worktree(checkout, path)
    assert str(path) in capsys.readouterr().err


@pytest.mark.parametrize("env_name", ["GIT_DIR", "GIT_WORK_TREE", "GIT_INDEX_FILE",
                                     "GIT_COMMON_DIR", "GIT_OBJECT_DIRECTORY"])
def test_inherited_git_overrides_refuse_at_start(checkout, tmp_path, env_name):
    """L-K6: presence, even with an empty value, refuses before planning."""
    origin = _ready(checkout, tmp_path)
    _unfetched_branch(checkout)
    before = _state(checkout, origin)
    for args in (RUN, ("run", "--dry-run", "--force")):
        result = _script(checkout, checkout, "train", *args, env={**os.environ, env_name: ""})
        _assert_refused(result, f"inherited Git environment: {env_name}")
    _assert_unfetched(checkout)
    assert _state(checkout, origin) == before


def test_git_override_set_after_import_refuses_before_planning(checkout, monkeypatch, capsys):
    """L-K6: sibling Git helpers read the environment at call time."""
    train = _load_train(checkout)
    monkeypatch.setenv("GIT_DIR", "")

    def unexpected(*args, **kwargs):
        pytest.fail("the train reached planning with a Git override")

    monkeypatch.setattr(train, "plan", unexpected)
    assert _run_in_process(train, checkout) == 2
    assert "inherited Git environment: GIT_DIR" in capsys.readouterr().err


@pytest.mark.parametrize("kind", ["staging", "preboard"])
def test_owned_worktree_remove_failure_refuses_before_batch(checkout, tmp_path, monkeypatch, capsys, kind):
    """L-K7: Git removal is mandatory for each old path before a real run."""
    origin = _ready(checkout, tmp_path)
    train = _load_train(checkout)
    path = train._train_worktree(checkout) if kind == "staging" else train._preboard_worktree(checkout)
    _git(checkout, "worktree", "add", "-qb", "train/stale", str(path), "main")
    (path / "sentinel").write_text("sentinel\n")
    before = _state(checkout, origin)
    git = train._git
    removed = []

    def fail_remove(root, *args, **kwargs):
        if args == ("worktree", "remove", "--force", str(path)):
            removed.append(path)
            return subprocess.CompletedProcess(args, 1, "", "injected remove failure")
        return git(root, *args, **kwargs)

    def unexpected(*args, **kwargs):
        pytest.fail("the train started a batch despite a failed clear")

    monkeypatch.setattr(train, "_git", fail_remove)
    monkeypatch.setattr(train, "_run_batch", unexpected)
    assert _run_in_process(train, checkout, preboard="true", push=True) == 2
    said = capsys.readouterr()
    assert str(path) in said.err and "injected remove failure" in said.err
    assert "departing" not in said.out and "cleaned up" not in said.err
    assert removed == [path]
    assert (path / "sentinel").read_text() == "sentinel\n"
    assert _git(path, "symbolic-ref", "--short", "HEAD").stdout.strip() == "train/stale"
    assert _state(checkout, origin) == before


@pytest.mark.parametrize("owned", [False, True])
def test_cleanup_preserves_protected_worktree_and_branch(checkout, monkeypatch, capsys, owned):
    """AC-13: cleanup never bypasses Git or deletes a branch after a failed clear."""
    train = _load_train(checkout)
    path = train._train_worktree(checkout)
    _git(checkout, "branch", "train/stamp")
    if owned:
        _git(checkout, "worktree", "add", "-q", str(path), "train/stamp")
        (path / "sentinel").write_text("sentinel\n")
    else:
        _occupant(checkout, path, "unregistered directory")
    git = train._git
    removed = []

    def fail_remove(root, *args, **kwargs):
        if args[:2] == ("worktree", "remove"):
            removed.append(args[-1])
            return subprocess.CompletedProcess(args, 1, "", "injected remove failure")
        return git(root, *args, **kwargs)

    monkeypatch.setattr(train, "_git", fail_remove)
    train._cleanup(checkout, "stamp")
    assert removed == ([str(path)] if owned else [])
    assert (path / "sentinel").read_text() == "sentinel\n"
    assert _sha(checkout, "train/stamp") == _sha(checkout, "main")
    assert str(path) in capsys.readouterr().err


def test_probe_rebuild_remove_failure_cannot_turn_into_an_unchecked_boarding(
        checkout, tmp_path, monkeypatch, capsys):
    """L-K3/L-K7: the probe's 'not built' handler must let removal refusals escape."""
    origin = _ready(checkout, tmp_path)
    train = _load_train(checkout)
    path = train._preboard_worktree(checkout)
    before = _state(checkout, origin)
    git = train._git

    def fail_remove(root, *args, **kwargs):
        if args == ("worktree", "remove", "--force", str(path)):
            return subprocess.CompletedProcess(args, 1, "", "injected rebuild remove failure")
        return git(root, *args, **kwargs)

    monkeypatch.setattr(train, "_git", fail_remove)
    assert _run_in_process(train, checkout, suite=None, preboard="test ! -f src/a.py", push=True) == 2
    said = capsys.readouterr()
    assert "injected rebuild remove failure" in said.err
    assert "not pre-checked" not in said.err and "cleaned up" not in said.err
    assert path.is_dir()
    assert _state(checkout, origin)["local main"] == before["local main"]
    assert _state(checkout, origin)["origin main"] == before["origin main"]
    for rel in ("process-tower/reports.jsonl", "process-train/phases.jsonl"):
        assert _state(checkout, origin)[rel] == before[rel]


@pytest.mark.parametrize("exit_kind", ["normal", "environment", "disk-full", "sigterm", "interrupt"])
def test_preboard_final_clear_failure_preserves_exit_and_never_blames_candidate(
        checkout, tmp_path, monkeypatch, capsys, exit_kind):
    """AC-13 / L-K7: a final clear failure must not mask an active train failure."""
    origin = _ready(checkout, tmp_path)
    train = _load_train(checkout)
    path = train._preboard_worktree(checkout)
    before = _state(checkout, origin)
    git = train._git
    probes = []

    def probe(_root, _stamp, built, *args, **kwargs):
        red = (built / "src/a.py").exists()
        probes.append(red)
        if len(probes) == 4:
            if exit_kind == "disk-full":
                raise train.DiskFull("injected full disk")
            if exit_kind == "sigterm":
                raise SystemExit(143)
            if exit_kind == "interrupt":
                raise KeyboardInterrupt
        return ("red" if red else "green"), None

    def fail_final_clear(root, *args, **kwargs):
        if len(probes) == 4 and args == ("worktree", "remove", "--force", str(path)):
            return subprocess.CompletedProcess(args, 1, "", "injected final clear failure")
        return git(root, *args, **kwargs)

    monkeypatch.setattr(train, "_marked_sh", probe)
    monkeypatch.setattr(train, "_git", fail_final_clear)
    run_options = dict(preboard="test ! -f src/a.py", push=True,
                       preflight="false" if exit_kind == "environment" else None)
    if exit_kind == "sigterm":
        with pytest.raises(SystemExit) as exc:
            _run_in_process(train, checkout, **run_options)
        assert exc.value.code == 143
    elif exit_kind == "interrupt":
        with pytest.raises(KeyboardInterrupt):
            _run_in_process(train, checkout, **run_options)
    else:
        expected = 2 if exit_kind == "normal" else 1
        assert _run_in_process(train, checkout, **run_options) == expected

    assert probes == [False, True, True, False]
    said = capsys.readouterr()
    assert "injected final clear failure" in said.err
    assert "report: blocked" not in said.err
    assert path.is_dir()
    assert "-preboard" in _git(path, "symbolic-ref", "--short", "HEAD").stdout
    assert not train._train_worktree(checkout).exists()
    after = _state(checkout, origin)
    for key in ("process-tower/reports.jsonl", "local main", "origin main"):
        assert after[key] == before[key]
    if exit_kind == "normal":
        assert after["process-train/phases.jsonl"] == before["process-train/phases.jsonl"]
    else:
        row = _phases(checkout)[-1]
        if exit_kind in ("disk-full", "environment"):
            assert row["result"] == "environment"
            assert ("injected full disk" if exit_kind == "disk-full" else "the preflight") in said.err
        else:
            assert row["result"] == "red"


def test_rejected_push_preserves_staging_and_branch_when_remove_fails(checkout, tmp_path, monkeypatch, capsys):
    """AC-13: a failed Git removal leaves the rejected push available for inspection."""
    origin = _ready(checkout, tmp_path)
    hook = origin / "hooks/pre-receive"
    hook.write_text("#!/bin/sh\necho 'protected branch' >&2\nexit 1\n")
    hook.chmod(0o755)
    train = _load_train(checkout)
    path = train._train_worktree(checkout)
    before = _state(checkout, origin)
    git = train._git

    def fail_remove(root, *args, **kwargs):
        if args == ("worktree", "remove", "--force", str(path)):
            return subprocess.CompletedProcess(args, 1, "", "injected rejected-push clear failure")
        return git(root, *args, **kwargs)

    monkeypatch.setattr(train, "_git", fail_remove)
    assert _run_in_process(train, checkout, push=True) == 1
    said = capsys.readouterr()
    assert "origin rejected it" in said.err
    assert "injected rejected-push clear failure" in said.err
    branch = _git(path, "symbolic-ref", "--short", "HEAD").stdout.strip()
    assert branch.startswith("train/")
    assert _sha(path) == _sha(checkout, branch)
    assert (path / "src/a.py").is_file()
    after = _state(checkout, origin)
    for key in ("local main", "origin main"):
        assert after[key] == before[key]
