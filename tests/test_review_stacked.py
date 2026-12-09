"""#540: a stacked branch's full-round REVIEW line after its base branch lands.

S1: the base lands at its exact tip (valid already). S2: the base is rewritten
(rebased or squashed) before it lands, as the same change (E1). S3: the base
lands by merge and the head merged it (stays refused, dropped as a residual)."""
import importlib
import importlib.util
import subprocess
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

JOURNAL = ".process-work/journal"
ARCHIVE = ".process-work/plans/archive"
_CR = Path(__file__).resolve().parents[1] / "template/scripts/process/check_review.py"


def _cr():
    # loaded straight from the template tree: no __pycache__ may land there
    before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    try:
        spec = importlib.util.spec_from_file_location("cr_stacked", _CR)
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
    return module


def _git(root: Path, *args: str, check: bool = True):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=check)


def _sha(root: Path, rev: str = "HEAD") -> str:
    return _git(root, "rev-parse", rev).stdout.strip()


def _commit(root: Path, rel: str, body: str, msg: str | None = None) -> str:
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(body, encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", msg or f"add {rel}")
    return _sha(root)


def _identity(root: Path) -> None:
    _git(root, "config", "user.email", "t@example.com")
    _git(root, "config", "user.name", "Test")
    _git(root, "config", "commit.gpgsign", "false")


def _publish(root: Path, rev: str = "main") -> None:
    """origin/main (and origin/HEAD) as a fetch would leave them."""
    _git(root, "update-ref", "refs/remotes/origin/main", _sha(root, rev))
    _git(root, "symbolic-ref", "refs/remotes/origin/HEAD", "refs/remotes/origin/main")


def _stack(root: Path, *, work: str = "stacked") -> dict:
    """main at the fork, branch `a` (two commits), branch `b` on `a` (one commit).
    origin/main at the fork. Returns the SHAs by name; HEAD on `b`."""
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _identity(root)
    s = {"fork": _commit(root, "README.md", "base\n")}
    _commit(root, "lib.py", "".join(f"line {i}\n" for i in range(20)))
    s["fork"] = _sha(root)
    _git(root, "checkout", "-q", "-b", "a")
    s["a1"] = _commit(root, "a.py", "a = 1\n")
    s["a"] = _commit(root, "lib.py", "".join(f"line {i}\n" if i != 10 else "line ten\n"
                                             for i in range(20)))
    _git(root, "checkout", "-q", "-b", "b")
    _archived_plan(root, work)
    s["b"] = _commit(root, "b.py", "b = 1\n")
    _publish(root)
    return s


def _archived_plan(root: Path, work: str) -> None:
    d = root / ARCHIVE
    d.mkdir(parents=True, exist_ok=True)
    (d / f"2026-12-09-{work}.md").write_text("# Plan\n\ntier: 2\n", encoding="utf-8")


def _land(root: Path, s: dict, how: str) -> None:
    """Land branch `a` on main and publish origin/main; HEAD back on `b`."""
    _git(root, "checkout", "-q", "main")
    if how == "squash-at-fork":  # main still at the fork: the span starts at fork_of_base
        _git(root, "merge", "-q", "--squash", "a")
        _git(root, "commit", "-q", "-m", "a, squashed")
    elif how == "exact":
        _git(root, "merge", "-q", "--no-ff", "-m", "merge a", "a")
    else:
        s["m1"] = _commit(root, "other.py", "other = 1\n", "main moves on")
        if how == "squash":
            _git(root, "merge", "-q", "--squash", "a")
            _git(root, "commit", "-q", "-m", "a, squashed")
        else:
            _git(root, "checkout", "-q", "-B", "a2", "a")
            _git(root, "rebase", "-q", "main")
            _git(root, "checkout", "-q", "main")
            if how == "rebase-ff":
                _git(root, "merge", "-q", "--ff-only", "a2")
            else:  # rebase-noff
                _git(root, "merge", "-q", "--no-ff", "-m", "merge a2", "a2")
    s["landed"] = _sha(root)
    _publish(root)
    _git(root, "checkout", "-q", "b")


def _records(cr, base: str, head: str, work: str = "stacked") -> list[dict]:
    line = (f"REVIEW work={work} tier=2 reviewer=fresh model=cross "
            f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}")
    return [f for _ln, f in cr.parse_review_lines(line + "\n")[0]]


def _journal(root: Path, base: str, head: str, work: str = "stacked") -> None:
    d = root / JOURNAL
    d.mkdir(parents=True, exist_ok=True)
    (d / "2026-12-09.md").write_text(
        f"REVIEW work={work} tier=2 reviewer=fresh model=cross independence=bundle,non-implementing "
        f"verdict=pass round=1 base={base} head={head}\n", encoding="utf-8")


def _invalid(cr, root: Path, base: str, head: str, tip: str = "HEAD") -> str | None:
    records = _records(cr, base, head)
    return cr.invalid_full_rounds(root, records, tip).get(id(records[0]))


def _gate_refuses(cr, root: Path, monkeypatch) -> bool:
    monkeypatch.setenv("PROCESS_PUSH_TARGETS", "refs/heads/main")
    hard, _soft = cr.check(root)
    return any("malformed REVIEW line" in h and "is not the fork point" in h for h in hard)


# --- T1: characterisation -----------------------------------------------------------


def test_stacked_line_refused_before_its_base_lands(tmp_path, monkeypatch):
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])
    _journal(root, s["a"], s["b"])
    assert _gate_refuses(cr, root, monkeypatch)


def test_stacked_line_valid_after_exact_tip_landing(tmp_path, monkeypatch):
    """AC-1 (S1): the base lands at its exact tip by a --no-ff merge — valid today."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "exact")
    assert _invalid(cr, root, s["a"], s["b"]) is None
    _journal(root, s["a"], s["b"])
    assert not _gate_refuses(cr, root, monkeypatch)


@pytest.mark.parametrize("how", ["rebase-ff", "rebase-noff", "squash", "squash-at-fork"])
def test_rewritten_base_landed_as_the_same_change_is_valid(tmp_path, monkeypatch, how):
    """S2 / AC-11: the base was rebased (finish's fast-forward or a --no-ff merge) or
    squashed before it landed; the landed change is the same — the line stands."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, how)
    assert _invalid(cr, root, s["a"], s["b"]) is None
    _journal(root, s["a"], s["b"])
    assert not _gate_refuses(cr, root, monkeypatch)


def test_merge_landed_base_with_merged_head_stays_refused(tmp_path, monkeypatch):
    """AC-2 (S3): the base lands by merge, the head merges main — refused as today."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "exact")
    _git(root, "merge", "-q", "--no-ff", "-m", "b takes main", "origin/main")
    s["b2"] = _sha(root)
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b2"])
    _journal(root, s["a"], s["b2"])
    assert _gate_refuses(cr, root, monkeypatch)


# --- the writers and the coverage judge stay as they are ------------------------------


def test_writers_still_refuse_stacked_base(tmp_path):
    """AC-3: the writers' question (`full_round_base_problem`) stays strict, text
    unchanged; attest, the review bundle and form ask it and nothing relaxed."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    why = cr.full_round_base_problem(root, s["a"], s["b"])
    assert why == (f"base {s['a'][:12]} is not the fork point {s['fork'][:12]} of {s['b'][:12]} from "
                   f"origin/main — a full round reviews the whole branch from the integration branch "
                   f"(Tier 3 needs one); a stacked branch rebases onto origin/main first — a review "
                   f"always covers the whole branch from its fork point")
    assert _invalid(cr, root, s["a"], s["b"]) is None  # the gate's reading only
    attest = _attest_module()
    args = SimpleNamespace(work="stacked", tier="2", reviewer="fresh", model="cross",
                           independence="bundle,non-implementing", verdict="pass", round_="1")
    _line, problems = attest.build_line(args, root, rng=(s["a"], s["b"], []))
    assert why in problems, problems
    scripts = _CR.parent
    for name in ("attest.py", "make_review_bundle.py", "form.py"):
        text = (scripts / name).read_text(encoding="utf-8")
        assert "full_round_base_problem" in text and "_landed_base" not in text, name
        assert "_base_problem(" not in text.replace("full_round_base_problem(", ""), name


def _attest_module():
    scripts = str(_CR.parent)
    for name in ("attest", "attest_evidence", "check_review", "process_git"):
        sys.modules.pop(name, None)
    before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, scripts)
    try:
        return importlib.import_module("attest")
    finally:
        sys.dont_write_bytecode = before
        sys.path.remove(scripts)


def test_landed_base_keeps_code_coverage_rules(tmp_path):
    """AC-4: `_history` judges an E1 record as it judges the same tree's record
    from the fork; a later code commit is stale; an absent head with a wrong
    `patch=` is stale."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    stacked = cr.decide(cr._history(root, s["b"], s["b"], (), s["a"]), s["b"])
    forked = cr.decide(cr._history(root, s["b"], s["b"], (), s["fork"]), s["b"])
    assert stacked == forked
    assert stacked[0] == "fresh", stacked
    late = _commit(root, "b.py", "b = 2\n", "unreviewed")
    verdict, why = cr.decide(cr._history(root, s["b"], late, (), s["a"]), s["b"])
    assert verdict == "stale" and "b.py" in why, why
    absent = "1" * 40
    verdict, _why = cr.decide(cr._history(root, absent, late, (), s["a"], "0" * 32), absent)
    assert verdict == "stale"


# --- forged refs, shallow and grafted history ------------------------------------------


@pytest.mark.parametrize("shape", ["local-main", "forged-local-main", "heads-origin-main",
                                   "heads-origin-main-shadowing", "other-remote"])
def test_landed_base_refused_on_local_ref_only(tmp_path, shape):
    """AC-5: only a remote-tracking integration ref (read as refs/remotes/<ref>)
    may hold the landing."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    landed = s["landed"]
    if shape != "heads-origin-main-shadowing":
        _git(root, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
        _git(root, "update-ref", "-d", "refs/remotes/origin/main")
    if shape == "forged-local-main":
        _git(root, "update-ref", "refs/heads/main", landed)
    elif shape.startswith("heads-origin-main"):
        _git(root, "update-ref", "refs/heads/origin/main", landed)
        _git(root, "update-ref", "refs/heads/main", s["fork"])
        if shape == "heads-origin-main-shadowing":  # the real remote ref never saw the landing
            _git(root, "update-ref", "refs/remotes/origin/main", s["fork"])
    elif shape == "other-remote":  # a crafted remote ref that is no remote's default
        _git(root, "update-ref", "refs/remotes/fork/main", landed)
        _git(root, "update-ref", "refs/heads/main", s["fork"])
    why = _invalid(cr, root, s["a"], s["b"])
    assert why and "is not the fork point" in why, why


@pytest.mark.parametrize("how", ["shallow-file", "env"])
def test_landed_base_refused_in_shallow_clone(tmp_path, monkeypatch, how):
    """AC-6: a shallow clone, or GIT_SHALLOW_FILE in the environment, refuses."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    first = _git(root, "rev-list", "--max-parents=0", "HEAD").stdout.split()[0]
    if how == "shallow-file":
        (root / ".git/shallow").write_text(first + "\n", encoding="utf-8")
    else:
        shallow = tmp_path / "shallow"
        shallow.write_text(first + "\n", encoding="utf-8")
        monkeypatch.setenv("GIT_SHALLOW_FILE", str(shallow))
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])


def test_landed_base_ignores_replace_refs_and_grafts(tmp_path, monkeypatch):
    """AC-9: replace refs are never read; GIT_GRAFT_FILE and info/grafts (also in a
    linked worktree's common git dir) refuse."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    # the landed change differs from A (a gained line) — then a replace ref swaps in
    # an honest rebase for the landed commit
    _git(root, "checkout", "-q", "-B", "honest", "a")
    _git(root, "checkout", "-q", "main")
    _commit(root, "other.py", "other = 1\n", "main moves on")
    _git(root, "checkout", "-q", "-B", "a2", "a")
    _git(root, "rebase", "-q", "main")
    honest = _sha(root)
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--ff-only", "a2")
    _commit(root, "lib.py", "tampered\n", "landed, edited")
    _publish(root)
    _git(root, "checkout", "-q", "b")
    _git(root, "replace", _sha(root, "origin/main"), honest)
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])

    cr, root = _cr(), tmp_path / "q"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    assert _invalid(cr, root, s["a"], s["b"]) is None  # control
    graft = tmp_path / "grafts"
    graft.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_GRAFT_FILE", str(graft))
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])
    monkeypatch.delenv("GIT_GRAFT_FILE")

    wt = tmp_path / "wt"
    _git(root, "worktree", "add", "-q", "--detach", str(wt), s["b"])
    cr = _cr()
    assert _invalid(cr, wt, s["a"], s["b"]) is None  # control in the linked worktree
    (root / ".git/info").mkdir(exist_ok=True)
    (root / ".git/info/grafts").write_text("", encoding="utf-8")
    assert "is not the fork point" in _invalid(cr, wt, s["a"], s["b"])
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])


def test_ambiguous_fork_unchanged(tmp_path):
    """AC-10: a criss-cross head keeps today's refusal and text."""
    cr, root = _cr(), tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _identity(root)
    base = _commit(root, "README.md", "base\n")
    _git(root, "checkout", "-q", "-b", "feature")
    a1 = _commit(root, "feature.md", "a1\n")
    _git(root, "checkout", "-q", "main")
    b1 = _commit(root, "main.md", "b1\n")
    _git(root, "merge", "-q", "--no-ff", "-m", "main takes feature", a1)
    _publish(root)
    _git(root, "checkout", "-q", "feature")
    _git(root, "merge", "-q", "--no-ff", "-m", "feature takes main", b1)
    why = _invalid(cr, root, base, _sha(root))
    assert why.startswith("a full round's base must be the one fork point of the head: ")
    assert "merge bases" in why, why


# --- head shapes ------------------------------------------------------------------------


def test_landed_base_refused_when_head_merged_main(tmp_path):
    """AC-7: a head that merged the rewritten landing (`-s ours`) or any later main
    commit is refused; the earlier head's record stands after the tip merged main."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    _git(root, "checkout", "-q", "--detach", s["a"])
    _git(root, "merge", "-q", "-s", "ours", "-m", "keep A", s["landed"])
    b2 = _sha(root)
    assert _git(root, "rev-list", "--parents", "-n1", b2).stdout.split()[1:] == [s["a"], s["landed"]]
    assert "is not the fork point" in _invalid(cr, root, s["a"], b2, b2)
    _git(root, "checkout", "-q", "b")
    _git(root, "checkout", "-q", "main")
    _commit(root, "later.py", "later = 1\n", "main moves on again")
    _publish(root)
    _git(root, "checkout", "-q", "b")
    _git(root, "merge", "-q", "--no-ff", "-m", "b takes main", "origin/main")
    b3 = _sha(root)
    assert "is not the fork point" in _invalid(cr, root, s["a"], b3, b3)
    assert _invalid(cr, root, s["a"], s["b"], b3) is None


def test_landed_base_refused_when_base_not_ancestor_of_head(tmp_path):
    """AC-8: a forged record — base not an ancestor of its head, or base == head."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _git(root, "checkout", "-q", "-b", "c", s["fork"])
    c = _commit(root, "c.py", "c = 1\n")
    _git(root, "checkout", "-q", "b")
    _land(root, s, "rebase-ff")
    _git(root, "checkout", "-q", "c")
    assert "is not the fork point" in _invalid(cr, root, s["a"], c, c)
    _git(root, "checkout", "-q", "b")
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["a"], s["b"])


# --- E1: what counts as the same change ---------------------------------------------------


def _stack_with(root: Path, a_commits: list[tuple[str, str | None]]) -> dict:
    """As `_stack`, with branch `a` made of these (path, text or None = delete) commits."""
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _identity(root)
    _commit(root, "README.md", "base\n")
    s = {"fork": _commit(root, "lib.py", "".join(f"line {i}\n" for i in range(20)))}
    _git(root, "checkout", "-q", "-b", "a")
    for rel, text in a_commits:
        if text is None:
            _git(root, "rm", "-q", rel)
            _git(root, "commit", "-q", "-m", f"rm {rel}")
        else:
            _commit(root, rel, text)
    s["a"] = _sha(root)
    _git(root, "checkout", "-q", "-b", "b")
    s["b"] = _commit(root, "b.py", "b = 1\n")
    _publish(root)
    return s


def test_rewritten_base_with_added_then_deleted_file(tmp_path):
    cr, root = _cr(), tmp_path / "p"
    s = _stack_with(root, [("tmp.py", "t = 1\n"), ("a.py", "a = 1\n"), ("tmp.py", None)])
    _land(root, s, "rebase-ff")
    assert _invalid(cr, root, s["a"], s["b"]) is None
    cr, root = _cr(), tmp_path / "q"
    s = _stack_with(root, [("tmp.py", "t = 1\n"), ("a.py", "a = 1\n"), ("tmp.py", None)])
    _land(root, s, "squash")
    assert _invalid(cr, root, s["a"], s["b"]) is None


def test_rewritten_base_with_bookkeeping_conflict(tmp_path, monkeypatch):
    """The plan is archived and CHANGELOG.md resolved at landing: bookkeeping only."""
    monkeypatch.setenv("GIT_EDITOR", "true")  # GIT_EDITOR outranks core.editor
    cr, root = _cr(), tmp_path / "p"
    s = _stack_with(root, [(".process-work/plans/a.md", "# a\n"), ("CHANGELOG.md", "- a\n"),
                           ("a.py", "a = 1\n")])
    _git(root, "checkout", "-q", "main")
    _commit(root, "CHANGELOG.md", "- other\n", "main: changelog")
    _git(root, "checkout", "-q", "-B", "a2", "a")
    rebase = _git(root, "rebase", "-q", "main", check=False)
    assert rebase.returncode != 0  # CHANGELOG.md conflicts
    (root / "CHANGELOG.md").write_text("- other\n- a\n", encoding="utf-8")
    _git(root, "add", "CHANGELOG.md")
    _git(root, "rebase", "--continue")
    _commit(root, ".process-work/plans/archive/a.md", "# a\n", "archive the plan")
    _git(root, "rm", "-q", ".process-work/plans/a.md")
    _git(root, "commit", "-q", "-m", "archive: a")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "--ff-only", "a2")
    _publish(root)
    _git(root, "checkout", "-q", "b")
    assert _invalid(cr, root, s["a"], s["b"]) is None


@pytest.mark.parametrize("how", ["squash", "rebase-noff"])
def test_rewritten_base_refused_when_base_gained_commits(tmp_path, how):
    """The base branch gained a commit after the stacked branch forked; it landed
    as one squash or merge — not the reviewed base's change."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _git(root, "checkout", "-q", "a")
    _commit(root, "a3.py", "a3 = 1\n", "a gains a commit")
    _git(root, "checkout", "-q", "b")
    _land(root, s, how)
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])


def test_rewritten_base_refused_for_a_bookkeeping_only_base(tmp_path):
    cr, root = _cr(), tmp_path / "p"
    s = _stack_with(root, [("CHANGELOG.md", "- a\n"), (".process-work/plans/a.md", "# a\n")])
    _land(root, s, "rebase-ff")
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])


def test_rewritten_base_refused_for_an_evil_landing_merge(tmp_path):
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _git(root, "checkout", "-q", "main")
    _commit(root, "other.py", "other = 1\n", "main moves on")
    _git(root, "checkout", "-q", "-B", "a2", "a")
    _git(root, "rebase", "-q", "main")
    _git(root, "checkout", "-q", "main")
    _git(root, "merge", "-q", "-s", "ours", "-m", "merge a2, keep main", "a2")
    _publish(root)
    _git(root, "checkout", "-q", "b")
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])


def test_rewritten_base_refused_when_the_landing_was_reverted(tmp_path):
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "squash")
    _git(root, "checkout", "-q", "main")
    _git(root, "revert", "--no-edit", s["landed"])
    _publish(root)
    _git(root, "checkout", "-q", "b")
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])


def test_rewritten_base_refused_for_a_criss_cross_fork_of_the_base(tmp_path):
    """`_landed_base` on a base with two merge bases against the ref refuses."""
    cr, root = _cr(), tmp_path / "p"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _identity(root)
    _commit(root, "README.md", "base\n")
    _git(root, "checkout", "-q", "-b", "a")
    a1 = _commit(root, "a.py", "a = 1\n")
    _git(root, "checkout", "-q", "main")
    m1 = _commit(root, "m.py", "m = 1\n")
    _git(root, "merge", "-q", "--no-ff", "-m", "main takes a1", a1)
    ref = _sha(root)
    _git(root, "checkout", "-q", "a")
    _git(root, "merge", "-q", "--no-ff", "-m", "a takes m1", m1)
    base = _commit(root, "a2.py", "a2 = 1\n")
    head = _commit(root, "b.py", "b = 1\n")
    with pytest.raises(ValueError):
        cr.fork_point(root, ref, base)
    assert cr._landed_base(root, base, head, ref) is False


def test_rewritten_base_refused_when_the_landing_carries_more(tmp_path):
    """The landed squash edits the same files with one more hunk: git merges the
    base in with nothing to add, the names match — only the digest tells."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _git(root, "checkout", "-q", "main")
    _commit(root, "other.py", "other = 1\n", "main moves on")
    _git(root, "merge", "-q", "--squash", "a")
    lib = (root / "lib.py").read_text(encoding="utf-8").replace("line 1\n", "line one\n")
    (root / "lib.py").write_text(lib, encoding="utf-8")
    _git(root, "commit", "-q", "-am", "a, squashed, plus a hunk")
    _publish(root)
    _git(root, "checkout", "-q", "b")
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])


def test_landed_base_refuses_a_base_already_on_the_ref(tmp_path):
    """S1 needs no relaxation; `_landed_base` itself refuses a base the ref holds."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "exact")
    assert cr._landed_base(root, s["a"], s["b"], _sha(root, "origin/main")) is False


# --- the train's boarding check (T2b) --------------------------------------------------


def _train():
    scripts = str(_CR.parent)
    before = sys.dont_write_bytecode
    sys.dont_write_bytecode = True
    sys.path.insert(0, scripts)
    try:
        spec = importlib.util.spec_from_file_location("train_stacked", _CR.parent / "train.py")
        module = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(module)
    finally:
        sys.dont_write_bytecode = before
        sys.path.remove(scripts)
    return module


def _boarding_case(root: Path, case: str) -> tuple[dict, str, str]:
    """(SHAs, record base, record head) for a boarding case; HEAD at the head."""
    s = _stack(root)
    if case == "S3":
        _land(root, s, "exact")
        _git(root, "merge", "-q", "--no-ff", "-m", "b takes main", "origin/main")
        return s, s["a"], _sha(root)
    if case == "digest":
        _git(root, "checkout", "-q", "main")
        _commit(root, "other.py", "other = 1\n", "main moves on")
        _git(root, "merge", "-q", "--squash", "a")
        lib = (root / "lib.py").read_text(encoding="utf-8").replace("line 1\n", "line one\n")
        (root / "lib.py").write_text(lib, encoding="utf-8")
        _git(root, "commit", "-q", "-am", "a, squashed, plus a hunk")
        _publish(root)
        _git(root, "checkout", "-q", "b")
        return s, s["a"], s["b"]
    _land(root, s, "rebase-ff")
    if case == "ours":
        _git(root, "checkout", "-q", "--detach", s["a"])
        _git(root, "merge", "-q", "-s", "ours", "-m", "keep A", s["landed"])
        return s, s["a"], _sha(root)
    if case == "local":  # local main holds the landing, origin/main does not
        _git(root, "update-ref", "refs/remotes/origin/main", s["fork"])
    return s, s["a"], s["b"]


@pytest.mark.parametrize("case", ["S2", "S3", "digest", "local", "ours"])
def test_boarding_accepts_landed_base(tmp_path, monkeypatch, case):
    """AC-12: boarding accepts S2 and refuses S3, a mismatched digest, a local-only
    boarding base and an `-s ours` head — in `_standing_blocks` and
    `_origin_pass_problem`; `plan_cap_identities` gets the strict dict."""
    train, root = _train(), tmp_path / "p"
    s, base, head = _boarding_case(root, case)
    boarding = _sha(root, "main")  # what `_snapshot` pins: the local integration branch
    records = _records(train._review, base, head)
    relaxed, strict = train._pinned_invalid(root, boarding, head, records)
    assert id(records[0]) in strict
    assert (id(records[0]) in relaxed) is (case != "S2")

    # _standing_blocks: a block of round 1, the stacked pass of round 2
    d = root / JOURNAL
    d.mkdir(parents=True, exist_ok=True)
    common = "tier=2 reviewer=fresh model=cross independence=bundle,non-implementing"
    (d / "2026-12-09.md").write_text(
        f"REVIEW work=stacked {common} verdict=block round=1 base={base} head={head}\n"
        f"REVIEW work=stacked {common} verdict=pass round=2 base={base} head={head}\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "docs: attest")
    tip = _sha(root)
    caps = []
    real_caps = train._review.plan_cap_identities

    def spy(*args, invalid=None, **kw):
        caps.append(dict(invalid or {}))
        return real_caps(*args, invalid=invalid, **kw)

    monkeypatch.setattr(train._review, "plan_cap_identities", spy)
    fr = train._fresh_pass(root, boarding, tip)
    blocks = train._standing_blocks(root, boarding, tip, fr)
    assert (blocks == []) is (case == "S2"), blocks
    if case == "S2":
        assert caps and len(caps[-1]) == 2  # both records: strict
    else:
        assert blocks

    # _origin_pass_problem: the stacked pass is the proof only when it stands
    monkeypatch.setattr(train, "_standing_blocks", lambda *a, **k: [])
    monkeypatch.setattr(train, "_covers", lambda *a, fresh, **k: any(fresh(r) for r in a[5]))
    branch_passes = _records(train._review, base, head)
    always = train.Freshness(lambda r: True, lambda r: False, set(), fr.compared)
    problem = train._origin_pass_problem(root, boarding, tip, always, branch_passes, branch_passes,
                                         {"stacked"}, 2)
    assert (problem is None) is (case == "S2"), problem


# --- consumers, the walk cap, the memo ----------------------------------------------------


def _attest_block_then_pass(root: Path, base: str, head: str) -> str:
    d = root / JOURNAL
    d.mkdir(parents=True, exist_ok=True)
    common = "tier=2 reviewer=fresh model=cross independence=bundle,non-implementing"
    (d / "2026-12-09.md").write_text(
        f"REVIEW work=stacked {common} verdict=block round=1 base={base} head={head}\n"
        f"REVIEW work=stacked {common} verdict=pass round=2 base={base} head={head}\n", encoding="utf-8")
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "docs: attest (#540)")
    return _sha(root)


def test_landed_base_consumers_and_strict_rest(tmp_path):
    """AC-13 (T3): the relaxation reaches invalid_full_rounds, unchecked_full_rounds,
    standing_block_findings and valid_passes; superseded_records and the writers'
    question stay strict."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    tip = _attest_block_then_pass(root, s["a"], s["b"])
    records = _records(cr, s["a"], s["b"])
    assert cr.invalid_full_rounds(root, records, tip) == {}
    assert [r["head"] for r in cr.valid_passes(root, records, tip)] == [s["b"]]
    assert cr.standing_block_findings(root, tip) == []
    # a stale branch's record (head outside this push's history) is no unchecked one
    _git(root, "checkout", "-q", "-b", "next", "origin/main")
    _commit(root, "n.py", "n = 1\n")
    assert cr.unchecked_full_rounds(root, records, "HEAD") == 0
    _git(root, "checkout", "-q", "b")
    # strict: a later E1 round supersedes nothing; the writers refuse it
    common = "tier=2 reviewer=fresh model=cross independence=bundle,non-implementing"
    text = (f"REVIEW work=stacked {common} verdict=block round=1 base={s['a1']} head={s['b']}\n"
            f"REVIEW work=stacked {common} verdict=pass round=2 base={s['a']} head={s['b']}\n")
    pair = [f for _ln, f in cr.parse_review_lines(text)[0]]
    off = {id(pair[0]): "off the fork point"}
    assert cr.superseded_records(root, pair, off) == {}
    assert "is not the fork point" in cr.full_round_base_problem(root, s["a"], s["b"])


def test_landed_base_consumers_strict_control(tmp_path):
    """The same consumers refuse the line where E1 does not hold (a local landing)."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    _git(root, "update-ref", "refs/remotes/origin/main", s["fork"])
    _git(root, "update-ref", "refs/heads/main", s["fork"])
    tip = _attest_block_then_pass(root, s["a"], s["b"])
    records = _records(cr, s["a"], s["b"])
    assert id(records[0]) in cr.invalid_full_rounds(root, records, tip)
    assert cr.valid_passes(root, records, tip) == []
    assert cr.standing_block_findings(root, tip)


def test_landed_walk_cap(tmp_path, monkeypatch):
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    monkeypatch.setattr(cr, "_LANDED_WALK_CAP", 2)  # the walk has three commits
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])
    cr.clear_memo()
    monkeypatch.setattr(cr, "_LANDED_WALK_CAP", 3)
    assert _invalid(cr, root, s["a"], s["b"]) is None
    cr, root = _cr(), tmp_path / "q"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    monkeypatch.setattr(cr, "_LANDED_DIGEST_BUDGET", 0)
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])


def _hot_main(tmp_path: Path, name: str, how: str) -> tuple[Path, dict]:
    """Base `a` edits only lib.py; main then moves on twelve times, each commit
    touching lib.py and one shared hot file, before `a` lands at the tip."""
    root = tmp_path / name
    s = _stack_with(root, [("lib.py", "".join(f"line {i}\n" if i != 10 else "line ten\n"
                                              for i in range(20)))])
    _git(root, "checkout", "-q", "main")
    for i in range(12):
        lib = (root / "lib.py").read_text(encoding="utf-8") + f"extra {i}\n"
        (root / "lib.py").write_text(lib, encoding="utf-8")
        _commit(root, "hot.py", f"hot = {i}\n", f"main moves on {i}")
    if how == "squash-plus":
        _git(root, "merge", "-q", "--squash", "a")
        lib = (root / "lib.py").read_text(encoding="utf-8").replace("line 1\n", "line one\n")
        (root / "lib.py").write_text(lib, encoding="utf-8")
        _git(root, "commit", "-q", "-am", "a, squashed, plus a hunk")
    else:
        _git(root, "checkout", "-q", "-B", "a2", "a")
        _git(root, "rebase", "-q", "main")
        _git(root, "checkout", "-q", "main")
        _git(root, "merge", "-q", "--ff-only", "a2")
    _publish(root)
    _git(root, "checkout", "-q", "b")
    return root, s


def test_landed_span_name_reads_stay_under_the_budget(tmp_path, monkeypatch):
    """Attack R1-2: on a hot file every span holds the base's names; the span name
    reads share the digest budget, so the search stops (refuses) instead of
    asking git about every span of the walk."""
    cr = _cr()
    real = cr._git_bytes
    calls: list[tuple] = []

    def counting(root_, *args):
        if "--name-only" in args:
            calls.append(args)
        return real(root_, *args)

    monkeypatch.setattr(cr, "_git_bytes", counting)
    monkeypatch.setattr(cr, "_LANDED_DIGEST_BUDGET", 4)
    root, s = _hot_main(tmp_path, "p", "squash-plus")
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])
    walk = 13  # one name read per first-parent step
    assert len(calls) <= walk + 2 + 4, len(calls)  # + base names, what is left on the ref

    calls.clear()
    root, s = _hot_main(tmp_path, "q", "rebase-ff")
    assert _invalid(cr, root, s["a"], s["b"]) is None  # the landing at the tip is found first
    assert len(calls) <= walk + 2 + 4, len(calls)
    cr.clear_memo()
    monkeypatch.setattr(cr, "_LANDED_DIGEST_BUDGET", 1)  # one name read, no digest left
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])


def test_landed_base_cache_follows_refs(tmp_path, monkeypatch):
    """AC-13: one module, no clear_memo between the steps — each change of the
    preconditions at the same SHAs turns the answer; clear_memo drops the E1 entry."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")

    def valid() -> bool:
        return _invalid(cr, root, s["a"], s["b"]) is None

    assert valid()
    assert any(k[0] == "landed" for k in cr._PURE)
    # origin/main deleted, local main still at the landing (same SHA)
    _git(root, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    _git(root, "update-ref", "-d", "refs/remotes/origin/main")
    assert _sha(root, "main") == s["landed"]
    assert not valid()
    _publish(root)
    assert valid()
    graft = tmp_path / "grafts"
    graft.write_text("", encoding="utf-8")
    monkeypatch.setenv("GIT_GRAFT_FILE", str(graft))
    assert not valid()
    monkeypatch.delenv("GIT_GRAFT_FILE")
    assert valid()
    (root / ".git/info").mkdir(exist_ok=True)
    (root / ".git/info/grafts").write_text("", encoding="utf-8")
    assert not valid()
    (root / ".git/info/grafts").unlink()
    assert valid()
    first = _git(root, "rev-list", "--max-parents=0", "HEAD").stdout.split()[0]
    (root / ".git/shallow").write_text(first + "\n", encoding="utf-8")
    assert not valid()
    (root / ".git/shallow").unlink()
    assert valid()
    cr.clear_memo()
    assert not any(k[0] == "landed" for k in cr._PURE)


def _moved_on_unlanded(root: Path) -> tuple[dict, str]:
    """`_stack` with main moved on by one commit, `a` not landed."""
    s = _stack(root)
    _git(root, "checkout", "-q", "main")
    moved = _commit(root, "other.py", "other = 1\n", "main moves on")
    _publish(root)
    _git(root, "checkout", "-q", "b")
    return s, moved


def test_strict_fork_answer_follows_grafts(tmp_path, monkeypatch):
    """AC-13 (review R1): the strict fork answer is read fresh too — no clear_memo
    between the steps. A graft that makes the base the fork stands under the graft
    and refuses once the graft is removed at the same SHAs (and the reverse)."""
    graft = tmp_path / "grafts"
    cr, root = _cr(), tmp_path / "p"
    s, moved = _moved_on_unlanded(root)
    graft.write_text(f"{moved} {s['a']}\n", encoding="utf-8")  # main moved on from a
    monkeypatch.setenv("GIT_GRAFT_FILE", str(graft))
    assert _invalid(cr, root, s["a"], s["b"]) is None  # the strict rule, under the graft
    monkeypatch.delenv("GIT_GRAFT_FILE")
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])  # no false green

    cr, root = _cr(), tmp_path / "q"
    s, moved = _moved_on_unlanded(root)
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])
    graft.write_text(f"{moved} {s['a']}\n", encoding="utf-8")
    monkeypatch.setenv("GIT_GRAFT_FILE", str(graft))
    assert _invalid(cr, root, s["a"], s["b"]) is None


def test_strict_fork_answer_follows_a_published_ref(tmp_path):
    """AC-13 (review R1): a local-only main later published as origin/main at the
    same SHA turns the refusal into the landed answer, without clear_memo."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    _git(root, "symbolic-ref", "--delete", "refs/remotes/origin/HEAD")
    _git(root, "update-ref", "-d", "refs/remotes/origin/main")
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])  # local main only
    _publish(root)
    assert _sha(root, "origin/main") == _sha(root, "main")
    assert _invalid(cr, root, s["a"], s["b"]) is None


def test_landed_base_raises_when_git_cannot_run(tmp_path, monkeypatch):
    """Ruling 7: git that cannot run is not a refusal — it raises (the gate's
    GitUnavailable path), although GitUnavailable is also a ValueError."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")

    def broken(*_a, **_k):
        raise cr.GitUnavailable("git cannot run")

    monkeypatch.setattr(cr, "fork_point", broken)
    with pytest.raises(cr.GitUnavailable):
        cr._landed_base(root, s["a"], s["b"], _sha(root, "origin/main"))


def test_landed_base_refused_on_a_failed_shallow_read(tmp_path, monkeypatch):
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, "rebase-ff")
    real = cr._git_base

    def failing(root_, *args):
        return None if "--is-shallow-repository" in args else real(root_, *args)

    monkeypatch.setattr(cr, "_git_base", failing)
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])
    monkeypatch.setattr(cr, "_git_base", real)
    assert _invalid(cr, root, s["a"], s["b"]) is None


def test_rewritten_base_gained_commits_ff_reads_as_two_landings(tmp_path):
    """Known limit (reported): finish's fast-forward rebase puts each of A's commits
    on the first-parent chain, so a base that gained a commit after B forked lands
    as A's reviewed change followed by one more commit — graph-only, that cannot be
    told from A landing and another change landing after it. The line stands; the
    extra commit is main's, reviewed by A's own records, and B's content stays
    judged by `_history`."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _git(root, "checkout", "-q", "a")
    _commit(root, "a3.py", "a3 = 1\n", "a gains a commit")
    _git(root, "checkout", "-q", "b")
    _land(root, s, "rebase-ff")
    assert _invalid(cr, root, s["a"], s["b"]) is None
