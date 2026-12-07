"""Every process tool reads git path names NUL-separated (`-z`) through one owner.

Without `-z` git prints a name with a non-ASCII byte (or a newline, a tab, a
quote) in quotes with octal escapes. The quoted name matches no file: the train
read an archived Tier 2 plan under it, `git show` returned nothing, the tier
read 0 and the branch boarded without a review (downstream refutation). The
same pattern sat in the tower, the review bundle, dispatch, the digest and the
fix-streak note. And a name list git could not produce is no empty list: read
as "nothing in flight", a failing `git diff` made every plan somebody else's.
"""
import importlib.util
import json
import subprocess
import sys
from pathlib import Path

import pytest

NAMES = ["größe", "new\nline"]


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout


def _repo(out: Path) -> None:
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")


def _write(out: Path, rel: str, text: str) -> None:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _commit(out: Path, msg: str) -> None:
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", msg)


def _load(out: Path, script: str):
    sys.dont_write_bytecode = True
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location(f"{script}_names_under_test",
                                                  out / f"scripts/process/{script}.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def _train_plan(out: Path) -> dict:
    r = subprocess.run([sys.executable, str(out / "scripts/process/train.py"), "plan", "--json"],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    return {c["branch"]: c for c in json.loads(r.stdout)["candidates"]}


# --- train: an archived Tier 2 plan under a quoted name boards nothing unreviewed ---


@pytest.mark.parametrize("name", NAMES, ids=["umlaut", "newline"])
def test_train_does_not_board_a_tier2_plan_whose_name_git_quotes(render, tmp_path, name):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "1-thing")
    _write(out, "src/a.py", "a\n")
    _write(out, f".process-work/plans/archive/2026-09-20-{name}.md",
           "# Plan\n\ntier: 2\nissue: #1\n\n## Decisions\n")
    _commit(out, "feat: thing (#1)")
    _git(out, "checkout", "-q", "main")

    c = _train_plan(out)["1-thing"]

    assert not c["eligible"], c
    assert [p["tier"] for p in c["plans"]] == [2], c


def test_train_boards_a_reviewed_tier2_plan_with_a_non_ascii_name(render, tmp_path):
    """Twin: the real name is read, and its pass clears it."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "1-thing")
    _write(out, "src/a.py", "a\n")
    _write(out, ".process-work/plans/archive/2026-09-20-größe.md",
           "# Plan\n\ntier: 2\nissue: #1\n\n## Decisions\n")
    _write(out, ".process-work/journal/2026-09-20-größe.md",
           "REVIEW work=größe tier=2 reviewer=fresh model=cross "
           "independence=bundle,non-implementing verdict=pass round=1\n")
    _commit(out, "feat: thing (#1)")
    _git(out, "checkout", "-q", "main")

    c = _train_plan(out)["1-thing"]

    assert c["eligible"], c


def test_train_boards_nothing_when_git_cannot_list_a_branchs_files(render, tmp_path):
    """A name list git could not produce is no empty list."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "1-thing")
    _write(out, "src/a.py", "a\n")
    _write(out, ".process-work/plans/archive/2026-09-20-thing.md", "# Plan\n\ntier: 1\nissue: #1\n")
    _commit(out, "feat: thing (#1)")
    _git(out, "checkout", "-q", "main")
    train = _load(out, "train")
    real = train._paths

    def failing(root, *args):
        return None if args[:1] == ("diff",) else real(root, *args)

    train._paths = failing
    by = {c["branch"]: c for c in train.candidates(out, "main", "main")}

    assert not by["1-thing"]["eligible"], by
    assert any("git could not read" in r for r in by["1-thing"]["reasons"]), by


# --- tower, bundle, dispatch, digest, fix-streak: the real name, not the quoted one ---


@pytest.mark.parametrize("name", NAMES, ids=["umlaut", "newline"])
def test_tower_lists_an_active_plan_under_its_real_name(render, tmp_path, name):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    rel = f".process-work/plans/2026-09-20-{name}.md"
    _write(out, rel, "# Plan\n\ntier: 1\n")
    _commit(out, "docs: plan")

    assert rel in _load(out, "tower")._plan_paths_in_ref(out, "HEAD")


@pytest.mark.parametrize("name", NAMES, ids=["umlaut", "newline"])
def test_bundle_names_a_changed_image_under_its_real_name(render, tmp_path, name):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "1-thing")
    (out / f"shot-{name}.png").write_bytes(b"\x89PNG")
    _commit(out, "feat: shot")

    text = _load(out, "make_review_bundle")._ui_evidence(out, "main", [])

    shown = name.replace("\n", "\\n")  # a newline is escaped so the bullet stays one line
    assert f"- A shot-{shown}.png" in text, text


@pytest.mark.parametrize("name", NAMES, ids=["umlaut", "newline"])
def test_dispatch_reads_a_branchs_own_plan_under_its_real_name(render, tmp_path, name):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "1-thing")
    rel = f".process-work/plans/2026-09-20-{name}.md"
    _write(out, rel, "# Plan\n\ntier: 2\nissue: #1\n")
    _commit(out, "docs: plan")
    _git(out, "update-ref", "refs/remotes/origin/1-thing", "HEAD")
    _git(out, "update-ref", "refs/remotes/origin/main", "main")

    _tip, plans = _load(out, "dispatch")._own_plans_on_origin(out, "1-thing", local=True)

    assert plans == [rel], plans


@pytest.mark.parametrize("name", NAMES, ids=["umlaut", "newline"])
def test_dispatch_commit_touches_names_the_real_file(render, tmp_path, name):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _write(out, f"src/{name}.py", "x\n")
    _commit(out, "feat: file")

    assert _load(out, "dispatch")._commit_touches(out, "HEAD") == [f"src/{name}.py"]


def test_digest_names_a_screenshot_under_its_real_path(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    shots = out / ".process-work/reviews/thing"
    shots.mkdir(parents=True)
    (shots / "after-größe.png").write_bytes(b"\x89PNG")
    _commit(out, "feat: shot")

    lines = _load(out, "human_digest").section_ui_evidence(out, 30)

    from urllib.parse import quote
    text = "\n".join(lines)
    assert "**größe**" in text and f"[after]({quote('.process-work/reviews/thing/after-größe.png')})" in text, lines
    assert "\\303" not in text  # never git's quoted form


def test_fix_streak_counts_a_non_ascii_file_under_its_real_name(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "7-thing")
    for subject in ("fix: a", "fix: b", "fix: c"):
        p = out / "größe.py"
        p.write_text(p.read_text() + "x\n" if p.exists() else "x\n")
        _commit(out, subject)

    r = subprocess.run([sys.executable, str(out / "scripts/process/check_fix_streak.py"), "."],
                       cwd=out, capture_output=True, text=True)

    assert r.returncode == 0, r.stderr
    assert "3 fix commits on größe.py" in r.stdout, r.stdout


# --- AC-5: a failing `git diff` is "cannot tell", never "nothing in flight" ---


def _feature_with_plan(render, tmp_path, tier: int) -> Path:
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "1-thing")
    _write(out, ".process-work/plans/2026-09-20-thing.md", f"# Plan\n\ntier: {tier}\nissue: none\n")
    _commit(out, "feat: plan")
    return out


def test_paths_in_flight_is_none_when_git_cannot_list_the_range(render, tmp_path):
    out = _feature_with_plan(render, tmp_path, 2)
    review = _load(out, "check_review")
    real = review._git_bytes
    review._git_bytes = lambda root, *a: None if "diff" in a else real(root, *a)

    assert review.paths_in_flight(out) is None
    assert review.merge_base(out) is not None  # the base resolves: only the diff failed


def test_paths_in_flight_without_a_base_stays_empty(render, tmp_path):
    """Twin: no base is the documented degrade, not a failure."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _git(out, "init", "-q", "-b", "feature")

    assert _load(out, "check_review").paths_in_flight(out) == set()


def test_finish_blocks_when_git_cannot_list_the_paths_in_flight(render, tmp_path):
    out = _feature_with_plan(render, tmp_path, 1)
    finish = _load(out, "finish")
    finish.paths_in_flight = lambda root: None

    blockers, _tail = finish.check(out)

    assert any("could not list the paths this push carries" in b for b in blockers), blockers


def test_review_gate_treats_every_active_plan_as_in_flight_when_git_fails(render, tmp_path, monkeypatch):
    """A Tier 3 plan the push may carry is no longer "somebody else's" because git failed."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _write(out, ".process-work/plans/2026-09-20-thing.md", "# Plan\n\ntier: 3\nissue: none\n")
    _commit(out, "docs: plan on main")
    _git(out, "checkout", "-q", "-b", "1-thing")
    _write(out, "src/a.py", "a\n")
    _commit(out, "feat: code")
    monkeypatch.chdir(out)
    monkeypatch.setenv("PROCESS_PUSH_TARGETS", "refs/heads/main")
    review = _load(out, "check_review")
    assert not any("2026-09-20-thing.md" in h and "no clearing REVIEW" in h
                   for h in review.check(out)[0])  # twin: not in flight, not this push's
    review.paths_in_flight = lambda root: None

    hard, soft = review.check(out)

    assert any("2026-09-20-thing.md" in h and "no clearing REVIEW" in h for h in hard), hard
    assert any("could not list the paths this push carries" in s for s in soft), soft


# --- template update and the KPI cockpit read names with -z too ---


def _update_repo(render, tmp_path) -> Path:
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    return out


def test_template_update_restores_an_owned_file_whose_name_git_quotes(render, tmp_path):
    out = _update_repo(render, tmp_path)
    _write(out, "docs/größe.md", "own\n")
    _write(out, ".process-owned", "docs/größe.md\n")
    _commit(out, "docs: owned")
    (out / "docs/größe.md").write_text("overwritten\n", encoding="utf-8")
    tu = _load(out, "template_update")

    assert tu.restore_owned(out, tu.owned_patterns(out)) == ["docs/größe.md"]
    assert (out / "docs/größe.md").read_text(encoding="utf-8") == "own\n"


def test_template_update_finds_conflict_markers_in_a_file_whose_name_git_quotes(render, tmp_path):
    out = _update_repo(render, tmp_path)
    _write(out, "docs/größe.md", "own\n")
    _commit(out, "docs: file")
    (out / "docs/größe.md").write_text("<<<<<<< ours\na\n=======\nb\n>>>>>>> theirs\n", encoding="utf-8")

    assert _load(out, "template_update").leftover_conflicts(out, []) == ["docs/größe.md"]


def test_kpi_cockpit_reads_a_non_ascii_file_under_its_real_name(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {"telemetry": True}})
    _repo(out)
    _write(out, "src/größe.py", "x\n")
    _commit(out, "fix: size")

    commits = _load(out, "process_kpis")._git_commits("main")

    assert commits[0]["subject"] == "fix: size"
    assert commits[0]["files"] == {"src/größe.py"}, commits[0]


# --- refute of this change ---


def _drop_blob(out: Path, rev: str) -> None:
    """Remove a blob's loose object: git can no longer show it."""
    sha = _git(out, "rev-parse", rev).strip()
    (out / ".git/objects" / sha[:2] / sha[2:]).unlink()


def test_train_boards_nothing_when_an_open_question_plan_cannot_be_read(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "1-a")
    _write(out, ".process-work/plans/archive/2026-09-20-a.md", "# Plan\n\ntier: 1\nissue: #1\n")
    _write(out, "specs/x/spec.md", "- DECISION NEEDED 2026-09-20 owner: which db?\n")
    _commit(out, "feat: a (#1)")
    _git(out, "checkout", "-q", "main")
    _drop_blob(out, "1-a:specs/x/spec.md")

    c = _train_plan(out)["1-a"]

    assert not c["eligible"], c
    assert any("specs/x/spec.md" in r for r in c["reasons"]), c


def test_review_size_leaves_out_a_lock_file_whose_name_git_quotes(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "1-a")
    for folder in ("dür", "plain"):
        _write(out, f"{folder}/package-lock.json", "x\n" * 500)
    _commit(out, "chore: locks")

    assert _load(out, "make_review_bundle").review_size(out, "main") == (0, 0)


def test_review_size_follows_a_rename(render, tmp_path):
    """Twin: the -z rename form names the new path."""
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _write(out, "src/a.py", "x\n" * 50)
    _commit(out, "feat: a")
    _git(out, "checkout", "-q", "-b", "1-a")
    _git(out, "mv", "src/a.py", "src/größe.py")
    _commit(out, "refactor: rename")

    assert _load(out, "make_review_bundle").review_size(out, "main") == (1, 0)


def test_bundle_writes_a_newline_in_an_image_name_escaped(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    _git(out, "checkout", "-q", "-b", "1-a")
    (out / "new\nline.png").write_bytes(b"\x89PNG")
    _commit(out, "feat: shot")

    text = _load(out, "make_review_bundle")._ui_evidence(out, "main", [])

    assert "- A new\\nline.png" in text, text


def test_dispatch_commit_touches_is_none_when_git_cannot_read_the_commit(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)

    assert _load(out, "dispatch")._commit_touches(out, "0" * 40) is None


def test_template_update_skips_the_old_name_of_a_worktree_rename(render, tmp_path):
    out = _update_repo(render, tmp_path)
    _write(out, "docs/oldname.txt", "x\n")
    _commit(out, "docs: file")
    (out / "docs/oldname.txt").rename(out / "docs/neuü.txt")
    # the old name read as an entry of its own, three characters cut: "s/oldname.txt"
    _write(out, "s/oldname.txt", "<<<<<<< ours\n")
    _git(out, "add", "-N", "docs/neuü.txt")

    assert _load(out, "template_update").leftover_conflicts(out, []) == []


def test_tower_says_files_unknown_when_git_cannot_list_them(render, tmp_path):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    tower = _load(out, "tower")
    wt = {"branch": "1-thing", "ahead": 1, "behind": 0, "in_flight": [], "in_flight_unknown": True,
          "dirty": 0, "minutes_since_commit": 1}
    table = {"generated": "now", "integration_ref": "main", "worktrees": [wt], "elsewhere": [], "plans": [], "questions": [], "sessions": [],
             "reports": [], "reviews": {"pass": {}, "block": {}}, "lanes": [], "findings": [], "overlaps": [], "gates": []}

    text = tower.render(table)

    assert "files unknown in flight" in text and "0 file(s) in flight" not in text, text


def test_new_code_on_origin_is_none_when_git_cannot_list_the_commits(render, tmp_path, monkeypatch):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    dispatch = _load(out, "dispatch")
    real = dispatch._git
    monkeypatch.setattr(dispatch, "_tip_on_origin", lambda root, branch, fetch=True: _git(out, "rev-parse", "HEAD").strip())
    monkeypatch.setattr(dispatch, "_git", lambda root, *a: subprocess.CompletedProcess(a, 128, "", "boom")
                        if a[:1] == ("rev-list",) else real(root, *a))

    assert dispatch.new_code_on_origin(out, "main", fetch=False) is None


@pytest.mark.parametrize("name", NAMES, ids=["umlaut", "newline"])
def test_risk_register_pins_real_archive_names(render, tmp_path, name):
    out = render(tmp_path, {"project_name": "d", "modules": {}})
    _repo(out)
    path = f".process-work/plans/archive/{name}.md"
    _write(out, path, "## Residuals\n- R1 Keep `src/file.py`\n")
    _commit(out, "records")
    result = subprocess.run([sys.executable, str(out / "scripts/process/risks.py"), "list", "--json"],
                            cwd=out, capture_output=True, text=True, check=True)
    rows = json.loads(result.stdout)["risks"]
    assert rows[0]["source"] == path.replace("\n", r"\n")
    assert rows[0]["id"] == f"{name}:R1".replace("\n", r"\n")
