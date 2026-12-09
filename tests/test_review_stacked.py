"""#540: a stacked branch's full-round REVIEW line after its base branch lands.

S1: the base lands at its exact tip (valid already). S2: the base is rewritten
(rebased or squashed) before it lands, as the same change (E1). S3: the base
lands by merge and the head merged it (stays refused, dropped as a residual)."""
import importlib.util
import os
import subprocess
import sys
from pathlib import Path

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
    if how == "exact":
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


@pytest.mark.parametrize("how", ["rebase-ff", "rebase-noff", "squash"])
def test_rewritten_base_landed_as_the_same_change_is_valid(tmp_path, monkeypatch, how):
    """S2 / AC-11: the base was rebased (finish's fast-forward or a --no-ff merge) or
    squashed before it landed; the landed change is the same — the line stands."""
    cr, root = _cr(), tmp_path / "p"
    s = _stack(root)
    _land(root, s, how)
    # characterisation: refused today (#540) — E1 turns this valid
    assert "is not the fork point" in _invalid(cr, root, s["a"], s["b"])
    _journal(root, s["a"], s["b"])
    assert _gate_refuses(cr, root, monkeypatch)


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
