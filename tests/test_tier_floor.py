"""The tier floor (#275), opt-in behind `review_evidence.tier_floor`: armed at a trusted
ref, the review gate refuses a merge push whose carried plan declares a tier below the
floor its pushed paths reach. Flag off, every output equals the base."""
from __future__ import annotations

import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

from _helpers import TEMPLATE_SCRIPTS, init_repo, load_script

ARM = {"review_evidence": {"tier_floor": True}}
LOCAL_POLICY = "docs/process/model-policy.local.json"
RISK_PATHS = "docs/process/risk-paths.local.json"
MIGRATIONS = {"rules": [{"paths": ["db/migrations/**"], "tier": 3, "why": "migrations"}]}
STUB = '"""Stand-in: the gate without the floor."""\n\n\ndef findings(*_a, **_k):\n    return [], []\n'


def _git(root: Path, *args: str, check: bool = True) -> str:
    r = subprocess.run(["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                       capture_output=True, text=True, check=check)
    return r.stdout.strip()


def _write(root: Path, rel: str, text: str) -> None:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")


def _commit(root: Path, msg: str = "change") -> str:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "--allow-empty", "-m", msg)
    return _git(root, "rev-parse", "HEAD")


def _plan(tier: int | None, extra: str = "") -> str:
    head = f"tier: {tier}\n" if tier is not None else ""
    return f"# Plan\n\n{head}{extra}\n## Decisions\n"


def _drop_blob(root: Path, rev: str, rel: str) -> None:
    """Remove the loose object of `rel` at `rev`: git can list it but not read it."""
    oid = _git(root, "rev-parse", f"{rev}:{rel}")
    (root / ".git/objects" / oid[:2] / oid[2:]).unlink()


class Repo:
    """A rendered project on `main` (the integration branch), with `feature` checked out."""

    def __init__(self, render, tmp_path: Path, *, policy: object = ARM, rules: object = None,
                 seed: dict[str, str] | None = None, data: dict | None = None) -> None:
        self.root = out = render(tmp_path / "r", data or {"project_name": "demo"})
        if policy is not None:
            _write(out, LOCAL_POLICY, policy if isinstance(policy, str) else json.dumps(policy))
        if rules is not None:
            _write(out, RISK_PATHS, json.dumps(rules))
        for rel, text in (seed or {}).items():
            _write(out, rel, text)
        init_repo(out)
        self.base = _git(out, "rev-parse", "HEAD")
        _git(out, "checkout", "-q", "-b", "feature")

    def add(self, files: dict[str, str], msg: str = "feat: work") -> str:
        for rel, text in files.items():
            _write(self.root, rel, text)
        return _commit(self.root, msg)

    def gate(self, *, target: str = "refs/heads/main", shas: str | None = None) -> tuple[int, str]:
        env = {**os.environ, "PROCESS_PUSH_TARGETS": target, "PYTHONDONTWRITEBYTECODE": "1"}
        env.pop("PROCESS_PUSH_REMOTE_SHAS", None)
        if shas is not None:
            env["PROCESS_PUSH_REMOTE_SHAS"] = shas
        r = subprocess.run([sys.executable, str(self.root / "scripts/process/check_review.py"), "."],
                           cwd=self.root, capture_output=True, text=True, env=env)
        return r.returncode, r.stdout

    def base_gate(self, **kw) -> tuple[int, str]:
        """The same gate with the floor's one call answering nothing — the base."""
        path = self.root / "scripts/process/tier_floor.py"
        real = path.read_bytes() if path.exists() else None
        path.write_text(STUB, encoding="utf-8")
        try:
            return self.gate(**kw)
        finally:
            if real is None:
                path.unlink()
            else:
                path.write_bytes(real)


def _floor_lines(out: str) -> list[str]:
    return [ln for ln in out.splitlines() if "floor" in ln]


# --- AC-1 -------------------------------------------------------------------------------

def test_floor_refuses_a_plan_below_its_paths(render, tmp_path):
    r = Repo(render, tmp_path / "a")
    r.add({".process-work/plans/2026-12-20-x.md": _plan(1), "scripts/process/x.py": "X = 1\n"})
    rc, out = r.gate()
    assert rc == 1, out
    want = ".process-work/plans/2026-12-20-x.md: tier 1 is below the floor 3 — scripts/process/x.py (gate code)"
    assert any(want in ln and "  - " in ln for ln in out.splitlines()), out
    _rc, note = r.gate(target="refs/heads/feature")
    assert any(want in ln and "[note only" in ln for ln in note.splitlines()), note
    assert not any(want in ln and "note only" not in ln for ln in note.splitlines()), note

    m = Repo(render, tmp_path / "b", rules=MIGRATIONS)
    m.add({".process-work/plans/2026-12-20-m.md": _plan(2), "db/migrations/0002.sql": "select 1;\n"})
    rc, out = m.gate()
    assert rc == 1 and "tier 2 is below the floor 3 — db/migrations/0002.sql (migrations)" in out, out


# --- AC-2 -------------------------------------------------------------------------------

def test_merge_floor_uses_the_destination_old_sha(render, tmp_path):
    r = Repo(render, tmp_path)
    gate_change = r.add({"scripts/process/x.py": "X = 1\n"}, "feat: gate")
    _git(r.root, "update-ref", "refs/heads/main", gate_change)  # the local main already took it
    r.add({".process-work/plans/2026-12-20-x.md": _plan(1)}, "docs: plan")
    rc, out = r.gate(shas=r.base)
    assert rc == 1 and "tier 1 is below the floor 3 — scripts/process/x.py (gate code)" in out, out
    _rc, out = r.gate()  # no destination SHA: paths_in_flight's range, from the local main
    assert "below the floor" not in out, out


def test_destination_policy_arms_floor_with_stale_tracking_ref(render, tmp_path):
    r = Repo(render, tmp_path, policy=None)
    destination = r.add({LOCAL_POLICY: json.dumps(ARM)}, "chore: arm the floor")  # the remote's main
    r.add({".process-work/plans/2026-12-20-x.md": _plan(1), "scripts/process/x.py": "X = 1\n"})
    rc, out = r.gate(shas=destination)  # the local main still stands at the old base
    assert rc == 1 and "tier 1 is below the floor 3 — scripts/process/x.py (gate code)" in out, out


_STAMP_KEYS = """
import json, sys
from pathlib import Path
sys.dont_write_bytecode = True
sys.path.insert(0, "scripts/process")
import gate_runner as g, pre_push, merge_route

def key(shas):
    env = {"PROCESS_PUSH_TARGETS": "refs/heads/main"}
    if shas:
        env["PROCESS_PUSH_REMOTE_SHAS"] = shas
    ctx = g._stamp_context(Path("."), ["probe"], {"probe": (None, [sys.executable, "scripts/probe.py"])},
                           {"probe": {"command": ["scripts/probe.py"]}}, {}, env, None)
    return ctx and ctx[1]

def line(sha):
    return merge_route.RefLine("refs/heads/feature", "f" * 40, "refs/heads/main", sha)

sha = sys.argv[1]
print(json.dumps({"gate": [key(""), key(sha)],
                  "push": [pre_push._floor_skips_stamps(Path("."), []),
                           pre_push._floor_skips_stamps(Path("."), [line(sha)])]}))
"""


def _stamp_keys(root: Path, sha: str) -> dict:
    clean = {k: v for k, v in os.environ.items()
             if not k.startswith(("CI", "GITHUB_", "PROCESS_", "PRE_COMMIT_")) and k != "SKIP_SBOM"}
    p = subprocess.run([sys.executable, "-c", _STAMP_KEYS, sha], cwd=root, capture_output=True, text=True, env=clean)
    assert p.returncode == 0, p.stderr
    return json.loads(p.stdout)


@pytest.mark.parametrize("policy", ["armed", "absent", "invalid-json"])
def test_cached_green_does_not_cover_a_different_destination_range(render, tmp_path, policy):
    """Armed with a destination SHA known, the push neither reads nor writes the pre-push SHA
    stamp nor the gate-runner stamp: a green of one head covered another range or other
    trusted rules. Unarmed (an absent policy, or one that is no JSON: unarmed, as the
    review gate reads it), both stamps and their keys are the base's."""
    r = Repo(render, tmp_path, policy={"armed": ARM, "absent": None, "invalid-json": "{not json"}[policy])
    r.add({"scripts/probe.py": "print('ok')\n"}, "chore: probe")
    destination = r.add({"scripts/process/x.py": "X = 1\n"}, "feat: gate")
    keys = _stamp_keys(r.root, destination)
    no_sha, with_sha = keys["gate"]
    assert no_sha and keys["push"][0] is False, keys
    if policy == "armed":
        assert with_sha is None and keys["push"][1] is True, keys
        # a stricter rule at the integration target, HEAD, fork point and destination fixed
        _git(r.root, "checkout", "-q", "main")
        r.add({RISK_PATHS: json.dumps(MIGRATIONS)}, "chore: stricter rule")
        _git(r.root, "checkout", "-q", "feature")
        keys = _stamp_keys(r.root, destination)
        assert keys["gate"][1] is None and keys["push"][1] is True, keys
    else:
        assert with_sha == no_sha and keys["push"][1] is False, keys


# --- AC-3 -------------------------------------------------------------------------------

@pytest.mark.parametrize("home", ["archive", "spec", "rename"])
def test_every_carried_plan_snapshot_is_judged(render, tmp_path, home):
    seed = {".process-work/plans/2026-12-20-old.md": _plan(1)} if home == "rename" else None
    r = Repo(render, tmp_path, seed=seed)
    rel = {"archive": ".process-work/plans/archive/2026-12-20-x.md", "spec": "specs/001-x/plan.md",
           "rename": ".process-work/plans/2026-12-20-new.md"}[home]
    if home == "rename":
        _git(r.root, "mv", ".process-work/plans/2026-12-20-old.md", rel)
        r.add({"scripts/process/x.py": "X = 1\n"})
    else:
        r.add({rel: _plan(1), "scripts/process/x.py": "X = 1\n"})
    _write(r.root, rel, _plan(3))  # the worktree is no input: the commit is
    rc, out = r.gate()
    assert rc == 1 and f"{rel}: tier 1 is below the floor 3" in out, out


def test_deleted_archive_cannot_satisfy_floor_for_new_work(render, tmp_path):
    old = ".process-work/plans/archive/2026-12-01-old.md"
    r = Repo(render, tmp_path, seed={old: _plan(3)})
    _git(r.root, "rm", "-q", old)
    r.add({"scripts/process/x.py": "X = 1\n"})
    rc, out = r.gate()
    assert rc == 1 and "carries no plan" in out and "scripts/process/x.py (gate code)" in out, out


def test_retiering_and_archiving_uses_the_reviewed_destination(render, tmp_path):
    active = ".process-work/plans/2026-12-20-x.md"
    r = Repo(render, tmp_path, seed={active: _plan(1)})
    (r.root / ".process-work/plans/archive").mkdir(parents=True, exist_ok=True)
    _git(r.root, "mv", active, ".process-work/plans/archive/2026-12-20-x.md")
    r.add({".process-work/plans/archive/2026-12-20-x.md": _plan(3), "scripts/process/x.py": "X = 1\n"})
    _rc, out = r.gate()
    assert "below the floor" not in out and "carries no plan" not in out, out


def test_nested_archive_cannot_satisfy_the_merge_floor(render, tmp_path):
    r = Repo(render, tmp_path)
    r.add({".process-work/plans/archive/2026/2026-12-20-x.md": _plan(3), "scripts/process/x.py": "X = 1\n"})
    rc, out = r.gate()
    assert rc == 1 and "carries no plan" in out, out


def test_completed_archive_does_not_block_a_reviewed_followup(render, tmp_path):
    r = Repo(render, tmp_path, seed={".process-work/plans/archive/2026-12-01-old.md": _plan(1)})
    r.add({".process-work/plans/2026-12-20-x.md": _plan(3), "scripts/process/x.py": "X = 1\n"})
    _rc, out = r.gate()
    assert "below the floor" not in out and "carries no plan" not in out, out


def test_unreadable_inputs_refuse_when_armed(render, tmp_path):
    # a plan git cannot read at the pushed tip
    r = Repo(render, tmp_path / "plan")
    rel = ".process-work/plans/2026-12-20-x.md"
    r.add({rel: _plan(3, "unique words for a fresh blob\n"), "scripts/process/x.py": "X = 1\n"})
    _drop_blob(r.root, "HEAD", rel)
    rc, out = r.gate()
    assert rc == 1 and f"tier floor: {rel} cannot be read at the pushed tip" in out, out
    # a destination SHA the push cannot bound its range with
    r = Repo(render, tmp_path / "sha")
    r.add({".process-work/plans/2026-12-20-x.md": _plan(3), "scripts/process/x.py": "X = 1\n"})
    rc, out = r.gate(shas="1" * 40)
    assert rc == 1 and "tier floor: the destination's old SHA 1111111111" in out, out
    # an ambiguous fork point: the range cannot be listed
    r = Repo(render, tmp_path / "cross")
    a1 = r.add({".process-work/plans/2026-12-20-x.md": _plan(3), "scripts/process/x.py": "X = 1\n"})
    _git(r.root, "checkout", "-q", "main")
    b1 = r.add({"main-only.md": "b1\n"}, "main work")
    _git(r.root, "merge", "-q", "--no-ff", "-m", "main takes feature", a1)
    _git(r.root, "checkout", "-q", "feature")
    _git(r.root, "merge", "-q", "--no-ff", "-m", "feature takes main", b1)
    rc, out = r.gate()
    assert rc == 1 and "tier floor: the pushed range cannot be listed" in out, out


def test_trusted_policy_read_error_does_not_disarm_floor(render, tmp_path):
    r = Repo(render, tmp_path)
    r.add({".process-work/plans/2026-12-20-x.md": _plan(1), "scripts/process/x.py": "X = 1\n"})
    _git(r.root, "checkout", "-q", "main")
    r.add({LOCAL_POLICY: json.dumps({"review_evidence": {"tier_floor": True, "note": "main moved"}})},
          "chore: policy on main")
    _drop_blob(r.root, "main", LOCAL_POLICY)
    _git(r.root, "checkout", "-q", "feature")
    rc, out = r.gate()
    assert rc == 1 and "tier_floor: " in out and "the armed tier floor cannot read its policy" in out, out


# --- AC-4 -------------------------------------------------------------------------------

def test_escape_line_lifts(render, tmp_path):
    r = Repo(render, tmp_path)
    rel = ".process-work/plans/2026-12-20-x.md"
    r.add({rel: _plan(1, "tier-below-floor: a reformat of one hook, no behaviour\n"),
           "scripts/process/x.py": "X = 1\n"})
    _rc, out = r.gate()
    floor = _floor_lines(out)
    assert any("lifted by 'tier-below-floor: a reformat of one hook, no behaviour'" in ln
               and ln.startswith("review: note:") for ln in floor), out
    assert not any("below the floor" in ln and ln.startswith("  - ") for ln in floor), out
    for placeholder in ("<reason>", "TBD", "todo", "-", ""):
        r.add({rel: _plan(1, f"tier-below-floor: {placeholder}\n")})
        rc, out = r.gate()
        assert rc == 1 and any("tier 1 is below the floor 3" in ln and ln.startswith("  - ")
                               for ln in out.splitlines()), (placeholder, out)


def test_commented_escape_does_not_lift(render, tmp_path):
    r = Repo(render, tmp_path)
    for comment in ("<!-- tier-below-floor: a hidden reason -->\n",
                    "<!--\ntier-below-floor: a hidden reason\n-->\n"):
        r.add({".process-work/plans/2026-12-20-x.md": _plan(1, comment), "scripts/process/x.py": f"X = {len(comment)}\n"})
        rc, out = r.gate()
        assert rc == 1 and "lifted by" not in out, (comment, out)
        assert any("tier 1 is below the floor 3" in ln and ln.startswith("  - ") for ln in out.splitlines()), out


def _shadow(root: Path) -> dict:
    r = subprocess.run([sys.executable, str(root / "scripts/process/process_kpis.py"), "shadow", "--json"],
                       cwd=root, capture_output=True, text=True,
                       env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def test_kpis_counts_the_escape_line(render, tmp_path):
    data = {"project_name": "demo", "modules": {"telemetry": True}}
    seed = {".process-work/plans/archive/2026-12-01-old.md": _plan(1, "tier-below-floor: hook rename only\n")}
    r = Repo(render, tmp_path / "on", data=data, seed=seed)
    r.add({".process-work/plans/2026-12-20-x.md": _plan(0, "tier-below-floor: one gate typo\n"),
           ".process-work/plans/2026-12-20-y.md": _plan(0, "tier-below-floor: TBD\n")})
    armed = _shadow(r.root)
    kept = ("blocker_red_test", "cap2_would_stop", "changed_only_would_drop", "i2_matched_repair")
    assert tuple(armed) == (*kept, "tier_below_floor"), tuple(armed)  # decide by rule: four kept + floor
    row = armed["tier_below_floor"]
    assert row["count"] == 2, row
    assert {(p["plan"], p["reason"]) for p in row["plans"]} == {
        (".process-work/plans/archive/2026-12-01-old.md", "hook rename only"),
        (".process-work/plans/2026-12-20-x.md", "one gate typo")}, row
    off = Repo(render, tmp_path / "off", data=data, policy=None, seed=seed)
    assert tuple(_shadow(off.root)) == kept


# --- AC-5 -------------------------------------------------------------------------------

def test_plan_names_its_floor(render, tmp_path):
    r = Repo(render, tmp_path, rules=MIGRATIONS)
    rel = ".process-work/plans/2026-12-20-x.md"
    r.add({rel: _plan(3, "We add `db/migrations/0003.sql` and change `scripts/process/y.py`.\n")})
    _rc, out = r.gate(target="refs/heads/feature")
    note = next((ln for ln in out.splitlines() if f"{rel}: tier floor 3 from the paths it names" in ln), "")
    assert "db/migrations/0003.sql (migrations)" in note and "scripts/process/y.py (gate code)" in note, out
    assert note.startswith("review: note:"), out


def _bundle(root: Path, *args: str) -> bytes:
    out = root / ".process-work/bundle.md"
    r = subprocess.run([sys.executable, str(root / "scripts/process/make_review_bundle.py"), *args, "-o", str(out)],
                       cwd=root, capture_output=True, env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1"})
    assert r.returncode == 0, r.stderr.decode(errors="replace")
    data = out.read_bytes()
    out.unlink()
    return data


def test_armed_floor_preserves_supervised_bundle_input(render, tmp_path):
    r = Repo(render, tmp_path, rules=MIGRATIONS)
    rel = ".process-work/plans/2026-12-20-x.md"
    r.add({rel: _plan(1, "We change `scripts/process/y.py`.\n"), "scripts/process/y.py": "Y = 1\n"})
    slug = "2026-12-20-x"
    calls = [("--plan-review", "--plan", slug), ("--plan-review", "--plan", slug, "--supervised"),
             ("--plan", slug, "--skip-preflight"), ("--plan", slug, "--skip-preflight", "--supervised")]
    armed = [_bundle(r.root, *c) for c in calls]
    floor = r.root / "scripts/process/tier_floor.py"
    real = floor.read_bytes()
    floor.write_text(STUB, encoding="utf-8")
    _git(r.root, "update-index", "--skip-worktree", "scripts/process/tier_floor.py")  # no dirty-tree line
    try:
        base = [_bundle(r.root, *c) for c in calls]
    finally:
        floor.write_bytes(real)
        _git(r.root, "update-index", "--no-skip-worktree", "scripts/process/tier_floor.py")
    assert armed == base
    assert not any(b"tier floor" in b or b"below the floor" in b for b in armed)


# --- AC-6: a template update ------------------------------------------------------------

def _tv_git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, check=True, capture_output=True, text=True).stdout.strip()


def _tv_init(root: Path) -> None:
    root.mkdir(exist_ok=True)
    _tv_git(root, "init", "-q", "-b", "main")
    _tv_git(root, "config", "user.name", "Test")
    _tv_git(root, "config", "user.email", "t@example.com")


def _tv_commit(root: Path, msg: str = "fixture") -> str:
    _tv_git(root, "add", "-A")
    _tv_git(root, "commit", "-qm", msg)
    return _tv_git(root, "rev-parse", "HEAD")


def _load(name: str):
    return load_script(TEMPLATE_SCRIPTS / f"{name}.py", f"tier_floor_test_{name}")


@pytest.fixture
def update(tmp_path):
    """A project on release v1 with the floor armed, and branch `update` on release v2:
    v2 changes the gate file `scripts/process/gate.py` (`project_edit` sets the project's
    own v1 copy first, which v2 then restores to the exact release)."""
    def make(*, project_edit: bool = False, precommit: bool = False):
        import copier
        source, root = tmp_path / "source", tmp_path / "project"
        _tv_init(source)
        _write(source, "copier.yml", "_subdirectory: template\nproject_name:\n  default: demo\n")
        _write(source, "template/.copier-answers.yml.jinja", "{{ _copier_answers|to_nice_yaml }}\n")
        _write(source, "template/scripts/process/gate.py", "# v1\n")
        _write(source, "template/scripts/process/other.py", "# other\n")
        _write(source, "CHANGELOG.md", "# Changelog\n\n## 1.0.0\n\nInitial release.\n")
        if precommit:
            _write(source, "template/.pre-commit-config.yaml", "repos: []  # v1\n")
        _tv_commit(source)
        _tv_git(source, "tag", "v1.0.0")
        _write(source, "template/scripts/process/gate.py", "# v2\n")
        if precommit:
            _write(source, "template/.pre-commit-config.yaml", "repos: []  # v2\n")
        _write(source, "CHANGELOG.md", "# Changelog\n\n## 1.1.0\n\nChanged.\n\n## 1.0.0\n\nInitial release.\n")
        new_release = _tv_commit(source)
        _tv_git(source, "tag", "v1.1.0")
        copier.run_copy(str(source), str(root), vcs_ref="v1.0.0", defaults=True, quiet=True)
        _write(root, LOCAL_POLICY, json.dumps(ARM))
        if project_edit:
            _write(root, "scripts/process/gate.py", "# the project's own v1\n")
        _tv_init(root)
        base = _tv_commit(root)
        _tv_git(root, "checkout", "-qb", "update")
        copier.run_copy(str(source), str(root), vcs_ref="v1.1.0", defaults=True, overwrite=True, quiet=True)
        _tv_commit(root)
        verifier = _load("template_verify")
        _write(root, verifier.ACK, json.dumps({"base": base, "release": new_release, "owner": "steward"}))
        _write(root, ".process-work/plans/update.md", "# Update\n\ntier: 2\ntemplate-update: true\n\n## Decisions\n")
        _tv_commit(root)
        return root, base, verifier
    return make


def _check(root: Path, monkeypatch) -> list[str]:
    monkeypatch.setenv("PROCESS_PUSH_TARGETS", "refs/heads/main")
    monkeypatch.delenv("PROCESS_PUSH_REMOTE_SHAS", raising=False)
    monkeypatch.chdir(root)
    hard, _soft = _load("check_review").check(root)
    return hard


def _below(hard: list[str]) -> list[str]:
    return [h for h in hard if "below the floor" in h]


def test_template_update_exempts_only_released_blobs(update, monkeypatch):
    root, base, verifier = update()
    proof = verifier.verify(root, base, released=True)
    assert not proof["errors"] and "scripts/process/gate.py" in proof["released"], proof
    assert _below(_check(root, monkeypatch)) == []
    # mixed: a genuine project edit to another gate file is the only path named
    _write(root, "scripts/process/other.py", "# weakened locally\n")
    _tv_commit(root)
    below = _below(_check(root, monkeypatch))
    assert len(below) == 1 and "scripts/process/other.py (gate code)" in below[0], below
    assert "gate.py" not in below[0] and ".copier-answers.yml" not in below[0], below
    # a project edit to the policy inside the update still raises
    _tv_git(root, "checkout", "-q", "HEAD~1", "--", "scripts/process/other.py")
    _write(root, LOCAL_POLICY, json.dumps({"review_evidence": {"tier_floor": True}, "x": 1}))
    _tv_commit(root)
    below = _below(_check(root, monkeypatch))
    assert len(below) == 1 and f"{LOCAL_POLICY} (gate code)" in below[0], below
    assert verifier.fingerprint(verifier.verify(root, base)) == verifier.fingerprint(
        verifier.verify(root, base, released=True))


def test_template_update_restored_gate_file_is_exempt(update, monkeypatch):
    root, base, verifier = update(project_edit=True)
    assert "scripts/process/gate.py" in verifier.verify(root, base)["project_delta"]
    assert _below(_check(root, monkeypatch)) == []


def test_release_identical_pre_commit_config_is_exempt(update, monkeypatch):
    root, base, verifier = update(precommit=True)
    assert ".pre-commit-config.yaml" in verifier.verify(root, base, released=True)["released"]
    assert _below(_check(root, monkeypatch)) == []
    (root / ".pre-commit-config.yaml").write_text("repos: []  # the project's own\n", encoding="utf-8")
    _tv_commit(root)
    below = _below(_check(root, monkeypatch))
    assert len(below) == 1 and ".pre-commit-config.yaml (gate code)" in below[0], below


def _train(root: Path, passenger: dict[str, str] | None, *, chmod: str | None = None) -> None:
    """`train/t` from main: the update merged, then a second passenger off main."""
    _tv_git(root, "checkout", "-q", "-b", "p2", "main")
    for rel, text in (passenger or {}).items():
        _write(root, rel, text)
    if chmod:
        (root / chmod).chmod(0o755)
    _tv_commit(root, "p2")
    _tv_git(root, "checkout", "-q", "-b", "train/t", "main")
    _tv_git(root, "merge", "-q", "--no-ff", "-m", "train: merge update", "update")
    r = subprocess.run(["git", "merge", "-q", "--no-ff", "-m", "train: merge p2", "p2"], cwd=root,
                       capture_output=True, text=True)
    if r.returncode:  # the conflict on gate.py: the second passenger's edit wins
        for rel, text in (passenger or {}).items():
            _write(root, rel, text)
        _tv_git(root, "add", "-A")
        _tv_git(root, "commit", "-q", "--no-edit")


def test_train_checks_exempt_paths_at_the_pushed_tip(update, monkeypatch):
    root, _base, _verifier = update()
    _train(root, {"scripts/process/gate.py": "# p2 edits the released file\n"})
    below = _below(_check(root, monkeypatch))
    assert len(below) == 1 and "scripts/process/gate.py (gate code)" in below[0], below


def test_train_mode_change_is_not_release_identical(update, monkeypatch):
    root, _base, _verifier = update()
    _train(root, None, chmod="scripts/process/gate.py")
    assert _tv_git(root, "ls-tree", "HEAD", "--", "scripts/process/gate.py").startswith("100755")
    below = _below(_check(root, monkeypatch))
    assert len(below) == 1 and "scripts/process/gate.py (gate code)" in below[0], below


# --- AC-7: flag off is the base ---------------------------------------------------------

@pytest.mark.parametrize("case", ["data-file", "plain-tree", "no-integration-ref", "invalid-json"])
def test_flag_off_is_the_base(render, tmp_path, case):
    policy = "{not json" if case == "invalid-json" else ({"review_evidence": {"tier_floor": False}}
                                                         if case == "data-file" else None)
    r = Repo(render, tmp_path, policy=policy, rules=MIGRATIONS if case == "data-file" else None)
    r.add({".process-work/plans/2026-12-20-x.md": _plan(1, f"We change `{RISK_PATHS}`.\n"),
           "scripts/process/x.py": "X = 1\n", RISK_PATHS: json.dumps({"rules": []}),
           "db/migrations/0002.sql": "select 1;\n"})
    if case == "plain-tree":
        shutil.rmtree(r.root / ".git")
    if case == "no-integration-ref":
        _git(r.root, "branch", "-q", "-D", "main")
    for kw in ({}, {"target": "refs/heads/feature"}):
        got = r.gate(**kw)
        assert got == r.base_gate(**kw), got
        assert "floor" not in got[1], got
    probe = subprocess.run([sys.executable, "-c", (
        "import json, sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, 'scripts/process')\n"
        "import check_review, attest_evidence\n"
        f"text = 'We change `{RISK_PATHS}` and `scripts/process/x.py`.'\n"
        f"print(json.dumps([check_review.is_gate_path({RISK_PATHS!r}), list(check_review.GATE_FILES), "
        "attest_evidence.gate_code_mentions(text)]))")], cwd=tmp_path / "r", capture_output=True, text=True)
    assert probe.returncode == 0, probe.stderr
    gate, files, mentions = json.loads(probe.stdout)
    assert gate is False and RISK_PATHS not in files and len(files) == 16
    assert mentions == [[1, "scripts/process/x.py"]]


def test_flag_off_shadow_has_no_row(render, tmp_path):
    r = Repo(render, tmp_path, data={"project_name": "demo", "modules": {"telemetry": True}}, policy=None)
    r.add({".process-work/plans/2026-12-20-x.md": _plan(0, "tier-below-floor: a reason\n")})
    assert "tier_below_floor" not in _shadow(r.root)


def test_flag_off_preserves_template_verify_json(update, capsys):
    root, base, verifier = update()
    plain = verifier.verify(root, base)
    assert "released" not in plain and "released" in verifier.verify(root, base, released=True)
    assert "released" not in verifier.verify(root, base, worktree=True)
    assert verifier.main([str(root), "--base", base]) == 0
    report = json.loads(capsys.readouterr().out)
    assert "released" not in report and set(report) == set(verifier.verify(root, base, worktree=True))


def test_flag_off_preserves_gate_verdict_on_policy_read_error(render, tmp_path):
    r = Repo(render, tmp_path, policy={"review_evidence": {"tier_floor": False}})
    r.add({".process-work/plans/2026-12-20-x.md": _plan(1), "scripts/process/x.py": "X = 1\n"})
    _git(r.root, "checkout", "-q", "main")
    r.add({LOCAL_POLICY: json.dumps({"review_evidence": {"tier_floor": False, "note": "main moved"}})},
          "chore: policy on main")
    _drop_blob(r.root, "main", LOCAL_POLICY)
    _git(r.root, "checkout", "-q", "feature")
    got = r.gate()
    assert got == r.base_gate(), got
    assert "tier_floor" not in got[1] and "below the floor" not in got[1], got


# --- AC-8 -------------------------------------------------------------------------------

def test_branch_cannot_arm_or_lower_the_floor(render, tmp_path):
    # the flag armed only in the branch's own diff arms nothing
    r = Repo(render, tmp_path / "flag", policy=None)
    r.add({LOCAL_POLICY: json.dumps(ARM), ".process-work/plans/2026-12-20-x.md": _plan(1),
           "scripts/process/x.py": "X = 1\n"})
    _rc, out = r.gate()
    assert "floor" not in out, out
    # a rule added only in the branch's own diff is not applied; the data file raises to 3
    r = Repo(render, tmp_path / "rule")
    r.add({RISK_PATHS: json.dumps(MIGRATIONS), ".process-work/plans/2026-12-20-x.md": _plan(1),
           "db/migrations/0002.sql": "select 1;\n"})
    rc, out = r.gate()
    assert rc == 1 and f"tier 1 is below the floor 3 — {RISK_PATHS} (floor rules)" in out, out
    assert "(migrations)" not in out, out
    # a branch that drops the trusted rule still meets it
    r = Repo(render, tmp_path / "drop", rules=MIGRATIONS)
    r.add({RISK_PATHS: json.dumps({"rules": []}), ".process-work/plans/2026-12-20-x.md": _plan(1),
           "db/migrations/0002.sql": "select 1;\n"})
    rc, out = r.gate()
    assert rc == 1 and "db/migrations/0002.sql (migrations)" in out and "(floor rules)" in out, out


def test_no_plan_carried_is_refused(render, tmp_path):
    r = Repo(render, tmp_path)
    r.add({"scripts/process/x.py": "X = 1\n"})
    rc, out = r.gate()
    assert rc == 1 and "tier floor 3 from the paths this push carries" in out and "carries no plan" in out, out


def test_a_parser_exception_never_disarms_the_stamp_bypass(tmp_path, monkeypatch):
    """Code review r3 (lead at the cap): a RecursionError while reading the checkout's
    policy skips the stamps (the stricter side) instead of returning before the
    destination's policy is read; an empty SHA list keeps the base."""
    tf = load_script(TEMPLATE_SCRIPTS / "tier_floor.py")

    def boom(_root):
        raise RecursionError("deep")
    monkeypatch.setattr(tf, "_worktree_arms", boom)
    assert tf.skips_stamps(tmp_path, "a" * 40) is True
    assert tf.skips_stamps(tmp_path, "") is False
    monkeypatch.setattr(tf, "_worktree_arms", lambda _root: False)
    monkeypatch.setattr(tf, "arming", lambda *_a, **_k: (_ for _ in ()).throw(RecursionError("deep")))
    assert tf.skips_stamps(tmp_path, "a" * 40) is True
