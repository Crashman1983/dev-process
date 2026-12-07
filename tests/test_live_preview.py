"""V-a accepts only evidence bound to attest's plan and exact record commit."""
import datetime as dt
import json
import shlex
import sys
from pathlib import Path
from types import SimpleNamespace

import pytest

from _helpers import commit, git, git_out, load_script, run_py, write
from test_attest_evidence import AC_LINE, PLAN, PY_T, _attest
from test_ui_evidence import GEN, _commit, _enable_live, _manifest, _pair, _tier2, ue

REL = ".process-work/plans/2026-12-01-widget.md"
WORDS = 'The owner said "ready" after checking the whole screen.'
FILES = _pair("widget", rest="main-375-light")
AFTER = next(path for path in FILES if "/after-" in path)
STEM = Path(REL).stem
ARCHIVE = f".process-work/plans/archive/{STEM}.md"
TRY_REQUEST = (
    "Show the font at normal weight.\n\n~~~\n## Decisions\n"
    "tier: 3\nissue: #999\n- LIVE-ACCEPT quoted as part of the request"
)
TRY_STUB = f"# Try-out widget\n\ntier: 1\n\n## Anlass\n\n~~~~\n{TRY_REQUEST}\n~~~~\n\n## Decisions\n"
TOKENS = "app/ui/tokens.css"
TRY_FILES = {TOKENS: ":root { --font-weight: normal; }\n", **FILES}
ADVISORY = "frontend lane (paths/config): "


@pytest.fixture
def project(render_git, tmp_path):
    out = render_git(tmp_path / "project", {"project_name": "d", "modules": {"live_preview": True}})
    _enable_live(out)
    return out


def _work(root, files=None, plan=PLAN):
    _tier2(root, FILES if files is None else files, report=False, slug="widget",
           **{REL: plan, "tests/test_widget.py": PY_T.replace("test_x", "test_widget")})


def _accept(root, *args, work="widget", rel=REL, words=WORDS):
    return run_py(root / "scripts/process/live.py", "accept", "--work", work, "--plan", rel,
                  "--words", words, *args, cwd=root)


def _line(root, *, words=WORDS, date=None, head="HEAD"):
    return ue.live_acceptance_line(date or dt.date.today().isoformat(),
                                   git_out(root, "rev-parse", head),
                                   [git_out(root, "rev-parse", f"{head}:{AFTER}")[:7]], words)


def _record(root):
    result = _accept(root)
    assert result.returncode == 0, result.stderr
    return result.stdout.rstrip("\n")


def _commit_record(root):
    return git(root, "commit", "-qm", "docs(plan): live acceptance", "--only", "--", REL)


def _check(root, line, *args):
    return run_py(root / "scripts/process/live.py", "accept", "--check", "--work", "widget",
                  "--plan", REL, "--expected-line", line, *args, cwd=root)


def _try_stub(root):
    assert git_out(root, "symbolic-ref", "-q", "HEAD").startswith("refs/heads/")
    assert not git_out(root, "status", "--porcelain", "--untracked-files=all", "--ignore-submodules=none")
    write(root, REL, TRY_STUB)
    literal = f":(literal){REL}"
    git(root, "add", "--", literal)
    git(root, "commit", "-qm", "docs(plan): begin try-out", "--only", "--", literal)
    return git_out(root, "rev-parse", "HEAD")


def _try_keep(root, files, *, usable=True):
    message = "fix(ui): use normal font weight"
    if usable:
        message += f"\n\nusability: usable — owner accepted live: {WORDS}"
    for path, data in files.items():
        write(root, path, data)
    git(root, "add", "--", *(f":(literal){path}" for path in files))
    git(root, "commit", "-qm", message)
    head = git_out(root, "rev-parse", "HEAD")
    result = _accept(root, work=STEM)
    assert result.returncode == 0, result.stderr
    line = result.stdout.rstrip("\n")
    assert line == _line(root, date=ue.LIVE_ACCEPT.fullmatch(line)["date"], head=head)
    assert (root / REL).read_text(encoding="utf-8") == TRY_STUB + line + "\n"
    _commit_record(root)
    return git_out(root, "rev-parse", "HEAD"), line


def _try_check_args(line, ref):
    return ("accept", "--check", "--work", STEM, "--plan", REL,
            f"--expected-line={line}", "--commit", ref, "--show-frontend-lane")


def _git_state(root):
    return (
        (root / ".git/index").read_bytes(),
        git_out(root, "show-ref"),
        git_out(root, "--no-optional-locks", "status", "--porcelain", "--untracked-files=all"),
    )


@pytest.fixture
def tryout_lane(project, tmp_path):
    git(project, "checkout", "-q", "main")
    config = json.loads((project / ue.CONFIG).read_text())
    runs = tmp_path / "frontend-suite-runs"
    config["frontend_lane"] = {
        "paths": ["app/ui/**"], "contract": ["app/ui/api/**"], "excluded": ["app/ui/auth.ts"],
        "suite": f"git rev-parse HEAD >> {shlex.quote(str(runs))}", "screens": ["main-375-light"],
    }
    write(project, "docs/process/ui-hygiene.local.json", json.dumps({
        "token_owners": [TOKENS], "require_plan_for_shared": True,
    }))
    base = commit(project, ue.CONFIG, json.dumps(config), "test: opt in to frontend lane")
    git(project, "update-ref", "refs/remotes/origin/main", base)
    git(project, "checkout", "-qb", "tryout", base)
    _try_stub(project)
    return base, runs


def _try_attest(root, base, kept):
    report = ".process-work/reviews/widget/fast-review-r1.md"
    write(root, report, f"work: {STEM}\nphase: code\nround: 1\nreview: pass\n"
          f"artifact: base={base} head={kept}\n\nReviewed.\n")
    bundle = write(root.parent, "tryout-bundle.md", f"REVIEW_ARTIFACT base={base} head={kept}\n")
    result = run_py(root / "scripts/process/attest.py", "--work", STEM, "--tier", "1",
                    "--reviewer", "fresh", "--model", "gemini-neon",
                    "--independence", "non-implementing,bundle", "--verdict", "pass",
                    "--bundle", str(bundle), "--with", report, "--commit", ".", cwd=root)
    assert result.returncode == 0, (result.stdout, result.stderr)
    return git_out(root, "rev-parse", "HEAD")


def test_tryout_fenced_request_is_inert(project):
    """AC-1 exercises the documented stub against the existing plan readers."""
    tip = _try_stub(project)
    live = load_script(project / "scripts/process/live.py")
    assert live.work_plan_scope(project, STEM, tip) == ("ok", REL, [])
    readable = live.check_review.readable(TRY_STUB)
    assert readable.splitlines().count("## Decisions") == 1
    assert "tier: 1" in readable
    assert "tier: 3" not in readable and "LIVE-ACCEPT" not in readable and "#999" not in readable


def test_tryout_stash_round_trip_keeps_unrelated_files_and_recovery(project):
    """AC-1 smoke test of the literal pathspec and full-OID recipe."""
    edited, new = "app/ui/button.tsx", "app/ui/new.tsx"
    ignored, evidence = ".process-work/tmp/probe.png", next(iter(FILES))
    commit(project, edited, "before\n", "test: add baseline")
    _try_stub(project)
    write(project, edited, "now\n")
    write(project, new, "new\n")
    with (project / ".git/info/exclude").open("a", encoding="utf-8") as exclude:
        exclude.write(f"\n/{ignored}\n")
    write(project, ignored, "ignored")
    write(project, evidence, FILES[evidence])

    label = f"{STEM}-snapshot-one"
    git(project, "stash", "push", "--include-untracked", "-m", label,
        "--", f":(literal){edited}", f":(literal){new}")
    entries = git_out(project, "stash", "list", "--format=%H %gs").splitlines()
    oid, = [entry.split(" ", 1)[0] for entry in entries if entry.endswith(f": {label}")]
    assert (project / edited).read_text() == "before\n" and not (project / new).exists()
    write(project, "docs/unrelated.md", "other try\n")
    git(project, "stash", "push", "--include-untracked", "-m", "unrelated",
        "--", ":(literal)docs/unrelated.md")
    entries = git_out(project, "stash", "list", "--format=%H %gs")
    assert len(entries.splitlines()) == 2 and not entries.startswith(oid)
    assert git_out(project, "diff", "--name-only", f"{oid}^1", oid) == edited
    assert git_out(project, "ls-tree", "-r", "--name-only", f"{oid}^3") == new
    git(project, "stash", "apply", oid)
    assert (project / edited).read_text() == "now\n" and (project / new).read_text() == "new\n"
    assert (project / ignored).read_text() == "ignored"
    assert (project / evidence).read_bytes() == FILES[evidence]
    assert git_out(project, "stash", "list", "--format=%H %gs") == entries


@pytest.mark.parametrize("fixture", [GEN, "none — synthetic baseline covers this view"])
def test_tryout_keep_counts_and_d8_still_checks_manifest_and_usability(project, fixture):
    """AC-2: a valid record does not stand in for the Tier 1 D8 inputs."""
    git(project, "checkout", "-q", "main")
    config = json.loads((project / ue.CONFIG).read_text())
    config["ui_fixture"] = fixture
    base = commit(project, ue.CONFIG, json.dumps(config), "test: declare UI fixture policy")
    git(project, "update-ref", "refs/remotes/origin/main", base)
    files = {"app/ui/button.tsx": "export const fontWeight = 'normal';\n", **FILES}
    now = dt.datetime.now(dt.timezone.utc)
    complete = files | (_manifest("widget", generated_at=now.isoformat()) if fixture == GEN else {})
    cases = [("complete", complete, True, None), ("without-verdict", complete, False, "usability:")]
    if fixture == GEN:
        cases.append(("without-manifest", files, True, ue.FIXTURE_FILE))

    for branch, inputs, usable, diagnostic in cases:
        git(project, "checkout", "-qb", branch, base)
        _try_stub(project)
        tip, line = _try_keep(project, inputs, usable=usable)
        record = ue.live_acceptance(project, REL, tip, base=base)
        assert record.counts and record.line == line, record.reasons
        assert ue.LIVE_ACCEPT.fullmatch(line)["head"] == git_out(project, "rev-parse", f"{tip}^")
        result = run_py(project / "scripts/process/live.py", *_try_check_args(line, tip), cwd=project)
        assert result.returncode == 0, result.stderr
        findings, notes = ue.d8_findings(project, base, tip)
        assert not any("unarmed" in note for note in notes)
        if diagnostic is None:
            assert not findings, findings
        else:
            assert any(diagnostic in finding for finding in findings), findings


def test_tryout_advisory_uses_historical_fork_and_commit(project, monkeypatch, capsys):
    """AC-3: observe the call even when the optional dependency raises."""
    base = git_out(project, "rev-parse", "main")
    _try_stub(project)
    record, line = _try_keep(project, {"app/ui/button.tsx": "normal\n", **FILES})
    git(project, "tag", "keep-record", record)
    git(project, "checkout", "-q", "main")
    advanced = commit(project, "docs/later.md", "later\n", "docs: advance integration")
    git(project, "update-ref", "refs/remotes/origin/main", advanced)
    git(project, "checkout", "-qb", "later-work")
    commit(project, "docs/work.md", "other work\n", "docs: start another work")
    live = load_script(project / "scripts/process/live.py")
    assert live._fork(project, git_out(project, "rev-parse", "HEAD")) == advanced
    assert live._fork(project, record) == base
    calls = []

    def unavailable(*args):
        calls.append(args)
        raise RuntimeError("lane reader unavailable")

    monkeypatch.setitem(sys.modules, "frontend_lane", SimpleNamespace(eligibility=unavailable))
    monkeypatch.chdir(project / "docs")

    before = _git_state(project)
    assert live.main(list(_try_check_args(line, "keep-record"))) == 0
    assert calls == [(project.resolve(), base, record)]
    assert capsys.readouterr().out.splitlines() == [
        f"Live acceptance verified at {record}", ADVISORY + "unknown — normal route",
    ]
    assert _git_state(project) == before


@pytest.mark.parametrize(("lane", "advice"), [
    pytest.param((True, []), "eligible", id="eligible"),
    pytest.param((False, ["outside paths", "excluded auth"]),
                 "not eligible — outside paths; excluded auth", id="multiple-reasons"),
    pytest.param(None, None, id="missing"),
    pytest.param((1, []), None, id="not-bool"),
    pytest.param((False, []), None, id="no-reasons"),
    pytest.param((False, "read failure"), None, id="not-list"),
    pytest.param((True, [42]), None, id="not-string"),
    pytest.param([True, []], None, id="not-tuple"),
    pytest.param((False, [" "]), None, id="blank-reason"),
    pytest.param((False, ["outside paths\nextra line"]),
                 "not eligible — outside paths extra line", id="line-feed"),
    pytest.param((False, ["excluded auth\r\n  details\u2028more\r"]),
                 "not eligible — excluded auth details more", id="line-separators"),
    pytest.param((True, ["excluded auth"]), None, id="contradictory-reasons"),
])
def test_tryout_advisory_formats_lane_result(project, monkeypatch, capsys, lane, advice):
    """AC-3: a successful record check emits exactly one advisory line."""
    _work(project)
    line = _record(project)
    _commit_record(project)
    record = git_out(project, "rev-parse", "HEAD")
    live = load_script(project / "scripts/process/live.py")
    module = None if lane is None else SimpleNamespace(eligibility=lambda *args: lane)
    monkeypatch.setitem(sys.modules, "frontend_lane", module)
    monkeypatch.chdir(project)
    assert live.main(["accept", "--check", "--work", "widget", "--plan", REL,
                      f"--expected-line={line}", "--show-frontend-lane"]) == 0
    assert capsys.readouterr().out == (
        f"Live acceptance verified at {record}\n{ADVISORY}{advice or 'unknown — normal route'}\n"
    )


@pytest.mark.parametrize("error", ["RuntimeError", "SystemExit"])
def test_tryout_advisory_leaves_no_cache_on_failed_import(project, tmp_path, monkeypatch, error):
    """AC-3: an optional import failure leaves acceptance and the worktree alone."""
    _try_stub(project)
    tip, line = _try_keep(project, {"app/ui/button.tsx": "normal\n", **FILES})
    cache = tmp_path / "check-cache"
    monkeypatch.delenv("PYTHONDONTWRITEBYTECODE", raising=False)
    monkeypatch.setenv("PYTHONPYCACHEPREFIX", str(cache))
    scripts = project / "scripts/process"
    write(scripts, "frontend_lane.py", f"raise {error}('lane import unavailable')\n")
    result = run_py(scripts / "live.py", *_try_check_args(line, tip), cwd=project)
    assert result.returncode == 0, result.stderr
    assert result.stdout.splitlines()[-1] == ADVISORY + "unknown — normal route"
    assert not list(cache.rglob("check_review.*.pyc"))
    assert not list(cache.rglob("frontend_lane.*.pyc"))


@pytest.mark.parametrize("excluded", [False, True], ids=["shared-font-token", "declared-exclusion"])
def test_tryout_advisory_reads_real_frontend_lane_policy(project, tryout_lane, excluded):
    """AC-3: the pinned policy explains eligibility and the ordinary Tier 2 fallback."""
    base, runs = tryout_lane
    scripts = project / "scripts/process"
    excluded_path = "app/ui/auth.ts"
    files = TRY_FILES | {excluded_path: "export const authView = true;\n"} if excluded else TRY_FILES
    record, line = _try_keep(project, files)
    result = run_py(scripts / "live.py", *_try_check_args(line, record), cwd=project)
    advice = f"not eligible — {excluded_path}: excluded by base policy" if excluded else "eligible"
    expected = [f"Live acceptance verified at {record}", ADVISORY + advice]
    assert result.returncode == 0 and result.stdout.splitlines() == expected, result
    if excluded:
        kept = git_out(project, "rev-parse", f"{record}^")
        attested = _try_attest(project, base, kept)
        lane = load_script(scripts / "frontend_lane.py")
        assert lane.verdict(project, base, attested) == (False, [f"{excluded_path}: excluded by base policy"], None)
        hygiene = run_py(scripts / "check_ui.py", cwd=project)
        assert hygiene.returncode == 1 and "shared primitives and design tokens are Tier 2" in hygiene.stdout, hygiene
        (project / ARCHIVE).parent.mkdir(exist_ok=True)
        git(project, "mv", REL, ARCHIVE)
        commit(project, ARCHIVE, (project / ARCHIVE).read_text().replace("tier: 1", "tier: 2", 1),
               "classify under the ordinary shared-token rule")
        git(project, "checkout", "-q", "main")
        ordinary = run_py(scripts / "train.py", "plan", "--json", cwd=project)
        assert ordinary.returncode == 0, ordinary.stderr
        [candidate] = json.loads(ordinary.stdout)["candidates"]
        assert candidate["branch"] == "tryout" and not candidate["eligible"]
        assert any("Tier 2+ plan without a REVIEW pass" in reason for reason in candidate["reasons"])
        assert not runs.exists()

    git(project, "checkout", "-q", "main")
    config = json.loads((project / ue.CONFIG).read_text())
    del config["frontend_lane"]
    advanced = commit(project, ue.CONFIG, json.dumps(config), "test: opt out at the new base")
    git(project, "update-ref", "refs/remotes/origin/main", advanced)
    git(project, "checkout", "-qb", "later-work", advanced)
    commit(project, "docs/work.md", "separate work\n", "docs: start another work")
    before = _git_state(project)
    historical = run_py(scripts / "live.py", *_try_check_args(line, record), cwd=project)
    assert historical.returncode == 0 and historical.stdout.splitlines() == expected, historical
    assert _git_state(project) == before


@pytest.mark.parametrize("base_moved", [False, True], ids=["original-base", "moved-base"])
def test_tryout_keep_hands_off_to_frontend_lane_train(project, tryout_lane, base_moved):
    """AC-3 handoff: the train judges the kept chain against its boarding base."""
    base, runs = tryout_lane
    scripts = project / "scripts/process"
    lane = load_script(scripts / "frontend_lane.py")
    record, line = _try_keep(project, TRY_FILES)
    kept = git_out(project, "rev-parse", f"{record}^")
    checked = run_py(scripts / "live.py", *_try_check_args(line, record), cwd=project)
    assert checked.returncode == 0 and checked.stdout.splitlines() == [
        f"Live acceptance verified at {record}", ADVISORY + "eligible",
    ], checked
    pending = lane.verdict(project, base, record)
    assert not pending.ok and pending.suite is None and "attestation" in pending.reasons[0]
    attested = _try_attest(project, base, kept)
    verdict = lane.verdict(project, base, attested)
    assert verdict.ok and verdict.suite, verdict.reasons

    git(project, "checkout", "-q", "main")
    boarding_base = base
    if base_moved:
        # A new SHA with the same tree isolates the pinned-base check from path eligibility.
        git(project, "commit", "--allow-empty", "-qm", "advance integration")
        boarding_base = git_out(project, "rev-parse", "HEAD")
        git(project, "update-ref", "refs/remotes/origin/main", boarding_base)
        assert lane.eligibility(project, boarding_base, attested) == (True, [])
        stale = lane.verdict(project, boarding_base, attested)
        assert not stale.ok and stale.suite is None and "pinned base" in stale.reasons[0]

    result = run_py(scripts / "train.py", "run", "--frontend-lane", "--keep-branches", cwd=project)
    assert result.returncode == 0, (result.stdout, result.stderr)
    landed = git_out(project, "rev-parse", "main")
    if base_moved:
        assert "pinned base" in result.stdout, (result.stdout, result.stderr)
        assert landed == boarding_base and not runs.exists()
        assert not (project / ARCHIVE).exists()
    else:
        assert git_out(project, "rev-list", "--parents", "-n", "1", landed).split() == [landed, base, attested]
        assert runs.read_text().splitlines() == [landed]
        assert lane.verdict(project, base, landed) == verdict
        assert not (project / REL).exists()
        kept_plan = git_out(project, "rev-parse", f"{record}:{REL}")
        assert git_out(project, "rev-parse", f"{landed}:{ARCHIVE}") == kept_plan
    assert git_out(project, "rev-parse", "tryout", "tryout^", "tryout^^").splitlines() == [attested, record, kept]
    assert line in git_out(project, "show", f"tryout:{REL}").splitlines()


def test_tryout_advisory_requires_check_and_original_line(project):
    """AC-4: the advisory is available only in the verification flow."""
    result = _accept(project, "--show-frontend-lane")
    assert result.returncode == 2 and "--show-frontend-lane requires --check" in result.stderr
    result = run_py(project / "scripts/process/live.py", "accept", "--check", "--work", "widget",
                    "--plan", REL, "--show-frontend-lane", cwd=project)
    assert result.returncode == 2 and "--check requires the original --expected-line" in result.stderr


def _refused(root, why, *args, code=1, **kw):
    before = git_out(root, "rev-parse", "HEAD")
    status = git_out(root, "status", "--porcelain", "--untracked-files=all")
    path = root / kw.get("rel", REL)
    raw = path.read_bytes() if path.is_file() else None
    result = _accept(root, *args, **kw)
    assert result.returncode == code and why in result.stderr, result.stderr
    assert git_out(root, "rev-parse", "HEAD") == before
    assert git_out(root, "status", "--porcelain", "--untracked-files=all") == status
    if raw is not None:
        assert path.read_bytes() == raw
    return result.stderr


@pytest.mark.parametrize("plan,old,new", [
    (PLAN, PLAN, PLAN + "\n## Decisions\n\n{line}\n"),
    (PLAN + "\n## Decisions ###\n\n- An earlier decision.\n\n## Next\n",
     "- An earlier decision.\n", "- An earlier decision.\n{line}\n"),
    (PLAN.replace("\n", "\r\n") + "\r\n## Decisions\r\n\r\n- Keep these bytes.\r\n",
     "- Keep these bytes.\r\n", "- Keep these bytes.\r\n{line}\r\n"),
])
def test_accept_round_trips_through_attest(project, plan, old, new):
    _work(project, plan=plan)
    head = git_out(project, "rev-parse", "HEAD")
    expect = _line(project)
    result = _accept(project)
    assert result.returncode == 0, result.stderr
    line = result.stdout.rstrip("\n")
    assert line == expect
    match = ue.LIVE_ACCEPT.fullmatch(line)
    assert match["head"] == head
    assert match["shots"] == "@" + git_out(project, "rev-parse", f"HEAD:{AFTER}")[:7]
    assert match["w2"] == WORDS
    assert git_out(project, "rev-parse", "HEAD") == head
    assert (project / REL).read_bytes() == plan.replace(old, new.format(line=line)).encode()
    _commit_record(project)
    checked = _check(project, line)
    assert checked.returncode == 0, checked.stderr


def test_accept_prints_an_explicit_plan_commit_command(project):
    _work(project)
    result = _accept(project)
    assert result.returncode == 0, result.stderr
    assert result.stderr.strip() == f'git commit --only -m "docs(plan): live acceptance" -- {REL}'


@pytest.mark.parametrize("section", ["", "\n## Decisions\n\n- Earlier decision."])
def test_accept_at_eof_requires_a_committed_final_newline(project, section):
    plan = (PLAN + section).rstrip("\n")
    _work(project, plan=plan)
    _refused(project, "commit the missing final newline before the owner's last look")
    commit(project, REL, plan + "\n", "docs: add the plan's final newline")
    line = _record(project)
    _commit_record(project)
    checked = _check(project, line)
    assert checked.returncode == 0, checked.stderr


def test_accept_mid_file_preserves_a_missing_final_newline(project):
    prefix = PLAN + "\n## Decisions\n\n- Earlier decision.\n"
    suffix = "\n## Next\nlast line"
    _work(project, plan=prefix + suffix)
    line = _record(project)
    assert (project / REL).read_bytes() == (prefix + line + "\n" + suffix).encode()
    _commit_record(project)
    checked = _check(project, line)
    assert checked.returncode == 0, checked.stderr


@pytest.mark.parametrize("separator", ["\r", "\x0b", "\x0c", "\x1c", "\x1d", "\x1e", "\x85", "\u2028", "\u2029"])
def test_accept_refuses_odd_line_endings(project, separator):
    _work(project, plan=PLAN + f"One{separator}Two\n\n## Decisions\n\n## Next\n")
    _refused(project, "unsupported line ending")


def test_accept_refuses_ambiguous_shot_ids(project):
    duplicate = _pair("widget", rest="other-375-light")
    _work(project, files=FILES | duplicate)
    path = next(path for path in duplicate if "/after-" in path)
    diagnostic = _refused(project, "matches several judged pairs")
    assert AFTER in diagnostic and path in diagnostic


@pytest.mark.parametrize("scenario", ["unstaged", "untracked", "staged", "detached", "merge"])
def test_accept_needs_a_clean_worktree(project, scenario):
    _work(project)
    reason = "clean worktree"
    if scenario == "detached":
        git(project, "checkout", "--detach")
        reason = "detached"
    elif scenario == "merge":
        ours = git_out(project, "rev-parse", "HEAD")
        git(project, "checkout", "-qb", "side")
        side = commit(project, "docs/side.md", "side\n", "side work")
        git(project, "checkout", "feature")
        git(project, "merge", "--no-ff", "--no-commit", side)
        git(project, "restore", "--source", ours, "--staged", "--worktree", "--", "docs/side.md")
        reason = "merge in progress"
    elif scenario in {"unstaged", "staged"}:
        write(project, REL, PLAN + "\nUncommitted edits\n")
        if scenario == "staged":
            git(project, "add", "--", REL)
    else:
        write(project, "unknown.txt", "untracked")
    _refused(project, reason)


def test_accept_requires_an_integration_fork(project):
    _work(project)
    git(project, "branch", "-D", "main")
    git(project, "update-ref", "-d", "refs/remotes/origin/main")
    _refused(project, "no fork point")


def test_accept_diagnoses_fork_scoped_opt_in(project):
    pre_optin = git_out(project, "rev-parse", "main^")
    git(project, "branch", "-f", "main", pre_optin)
    git(project, "update-ref", "refs/remotes/origin/main", pre_optin)
    _work(project)
    _refused(project, f"ui_live_acceptance is not on at fork {pre_optin}")


@pytest.mark.parametrize(("scenario", "why"), [
    ("symlink", "tracked regular plan"),
    ("untracked", "tracked regular plan"),
    ("outside", "recognised plan"),
    ("duplicate-heading", "more than one"),
    ("wrong-plan", "does not match"),
    ("ambiguous", "ambiguous"),
    ("hidden", "readable"),
])
def test_accept_refuses_unsafe_plan_files(project, scenario, why):
    rel, work = REL, "widget"
    _work(project)
    if scenario == "symlink":
        target = write(project, "docs/target.md", PLAN)
        (project / rel).unlink()
        (project / rel).symlink_to(target)
    elif scenario == "untracked":
        rel = rel.replace("widget", "absent")
        with (project / ".git/info/exclude").open("a", encoding="utf-8") as fh:
            fh.write(f"\n/{rel}\n")
        write(project, rel, PLAN)
    elif scenario == "outside":
        rel = "docs/plan.md"
        write(project, rel, PLAN)
    elif scenario == "duplicate-heading":
        write(project, rel, PLAN + "\n## Decisions\n\n## Decisions ##\n")
    elif scenario == "wrong-plan":
        rel = rel.replace("widget", "other")
        write(project, rel, PLAN.replace("#7", "#8"))
    elif scenario == "ambiguous":
        work = "7"
        write(project, rel.replace("widget", "other"), PLAN)
    elif scenario == "hidden":
        write(project, rel, PLAN + "\n## Decisions\n\n<!-- open comment\n")
    if git_out(project, "status", "--porcelain"):
        git(project, "add", "-A")
        git(project, "commit", "-qm", "plan fixture")
    _refused(project, why, work=work, rel=rel)


@pytest.mark.parametrize("scenario", ["foreign", "inherited", "void"])
def test_accept_ignores_foreign_and_inherited_shots(project, scenario):
    if scenario == "inherited":
        files = FILES
        git(project, "checkout", "main")
        _commit(project, "docs: inherited screen", **files)
        git(project, "update-ref", "refs/remotes/origin/main", "HEAD")
        git(project, "checkout", "-B", "feature", "main")
    files = _pair("other") if scenario == "foreign" else FILES
    if scenario == "void":
        files = files | {f"{ue.VOID_DIR}/placeholder.png": FILES[AFTER]}
    _work(project, files=files)
    _refused(project, "no fresh judged pairs")


@pytest.mark.parametrize("words", ["", "TODO", "owner words\nbroken"])
def test_accept_refuses_placeholder_words(project, words):
    _work(project)
    _refused(project, "owner's words", words=words, code=2)


def test_accept_commit_counts_at_attest(project):
    _work(project)
    line = _record(project)
    _commit_record(project)
    assert _check(project, line).returncode == 0
    report = ".process-work/reviews/widget-r1.md"
    write(project, report, "work: widget\nround: 1\n" + AC_LINE)
    result = _attest(project, "--with", report)
    assert result.returncode == 0, result.stderr
    commit(project, report, "work: widget\nround: 1\nUsability: not usable — confirmed defect\n",
           "docs: report usability defect")
    report = ".process-work/reviews/widget-r2.md"
    write(project, report, "work: widget\nround: 2\n" + AC_LINE)
    result = _attest(project, "--with", report)
    assert result.returncode == 1 and "veto" in result.stderr, result.stderr


def _hook(project, body):
    path = write(project, ".git/hooks/pre-commit", "#!/bin/sh\n" + body)
    path.chmod(0o755)
    git(project, "config", "core.hooksPath", str(path.parent))


def test_rejected_hook_leaves_only_the_uncommitted_record(project):
    _work(project)
    _hook(project, "exit 1\n")
    head = git_out(project, "rev-parse", "HEAD")
    line = _record(project)
    raw = (project / REL).read_bytes()
    result = git(project, "commit", "-qm", "docs: accept", "--only", "--", REL, check=False)
    assert result.returncode != 0
    assert git_out(project, "rev-parse", "HEAD") == head
    assert git(project, "status", "--porcelain").stdout == f" M {REL}\n"
    assert (project / REL).read_bytes() == raw and (line + "\n").encode() in raw
    checked = _check(project, line)
    assert checked.returncode == 1 and "no LIVE-ACCEPT line" in checked.stderr, checked.stderr
    assert "git revert" not in checked.stderr


@pytest.mark.parametrize(("option", "value", "reason"), [
    ("--work", "widgte", "is missing"),
    ("--plan", REL.replace("widget", "widgte"), "does not match"),
    ("--expected-line", "", "pass the exact line accept printed"),
    ("--expected-line", "truncated", "pass the exact line accept printed"),
])
def test_check_refuses_typo_without_revert_advice(project, option, value, reason):
    _work(project)
    line = _record(project)
    _commit_record(project)
    if value == "truncated":
        value = line[:-1]
    result = _check(project, line, f"{option}={value}")
    assert result.returncode == 1 and reason in result.stderr, result.stderr
    assert "git revert" not in result.stderr


def test_check_refuses_an_amended_ui_commit_without_revert_advice(project):
    _work(project)
    line = _record(project)
    git(project, "commit", "--amend", "--no-edit", "--only", "--", REL)
    result = _check(project, line)
    assert result.returncode == 1 and "own commit" in result.stderr, result.stderr
    assert "split the record into its own commit" in result.stderr.lower()
    assert "git revert" not in result.stderr


@pytest.mark.parametrize("site", ["reader", "exact-diff"])
def test_check_read_error_does_not_suggest_revert(project, monkeypatch, capsys, site):
    _work(project)
    line = _record(project)
    _commit_record(project)
    live = load_script(project / "scripts/process/live.py")
    monkeypatch.chdir(project)

    def unreadable(*args):
        raise live.ui_evidence.GitFailed("test evidence read failed")

    if site == "reader":
        monkeypatch.setattr(live.ui_evidence, "_void_blobs", unreadable)
    else:
        monkeypatch.setattr(live, "git_bytes", lambda *args: None)
    assert live.main(["accept", "--check", "--work", "widget", "--plan", REL,
                      f"--expected-line={line}"]) == 1
    error = capsys.readouterr().err
    assert "could not read" in error or "cannot be read" in error
    assert "git revert" not in error


@pytest.mark.parametrize(("change", "reason"), [
    ("other-file", "own commit"), ("hook-line", "differs from the formatted line"),
    ("extra-blank", "exact insertion"), ("later-commit", "not the checked commit"),
    ("ignored-gitlink", "the record needs its own commit"),
    ("bad-expected", "not a formatted line"),
    ("hook-noncanonical", "differs from the formatted line"),
])
def test_accept_commit_shape(project, change, reason):
    _work(project)
    line = _record(project)
    if change == "hook-line":
        _hook(project, f"sed s/whole/entire/ '{REL}' > '{REL}.tmp' &&\n"
              f"mv '{REL}.tmp' '{REL}' && git add -- '{REL}'\n")
    if change == "hook-noncanonical":
        _hook(project, f"sed 's/^- LIVE-ACCEPT/* LIVE-ACCEPT/' '{REL}' > '{REL}.tmp' &&\n"
              f"mv '{REL}.tmp' '{REL}' && git add -- '{REL}'\n")
    if change == "extra-blank":
        with (project / REL).open("ab") as fh:
            fh.write(b"\n")
    if change == "bad-expected":
        alternate = "* " + line.removeprefix("- ")
        plan = (project / REL).read_bytes()
        write(project, REL, plan.replace(line.encode(), alternate.encode(), 1))
        line = alternate
    if change == "other-file":
        commit(project, "docs/extra.md", "extra\n", "docs: acceptance plus another file")
    elif change == "ignored-gitlink":
        head = git_out(project, "rev-parse", "HEAD")
        git(project, "config", "diff.ignoreSubmodules", "all")
        git(project, "add", "--", REL)
        git(project, "update-index", "--add", "--cacheinfo", f"160000,{head},added-module")
        git(project, "commit", "-qm", "docs: acceptance plus a gitlink")
    else:
        _commit_record(project)
    record_commit = git_out(project, "rev-parse", "HEAD")
    if change in {"bad-expected", "hook-line"}:
        record = ue.live_acceptance(project, REL, record_commit, base="main")
        expected = line.replace("whole", "entire") if change == "hook-line" else line
        assert record.counts and record.line == expected, record.reasons
    if change == "later-commit":
        commit(project, "docs/later.md", "later\n", "docs: update after acceptance")
    checked = git_out(project, "rev-parse", "HEAD")
    before = (project / REL).read_bytes()
    result = _check(project, line, "--show-frontend-lane") if change == "hook-line" else _check(project, line)
    assert result.returncode == 1 and reason in result.stderr, result.stderr
    assert ADVISORY not in result.stdout + result.stderr
    assert checked in result.stderr
    if change == "later-commit":
        assert record_commit in result.stderr and "git revert" not in result.stderr
    elif change in {"other-file", "ignored-gitlink"}:
        assert "split the record into its own commit" in result.stderr.lower()
        assert "git revert" not in result.stderr
    else:
        assert f"git revert {checked}" in result.stderr
    assert git_out(project, "rev-parse", "HEAD") == checked
    assert (project / REL).read_bytes() == before


def test_ui_commit_after_accept_goes_stale(project):
    _work(project)
    line = _record(project)
    _commit_record(project)
    checked = git_out(project, "rev-parse", "HEAD")
    commit(project, "app/ui/button.tsx", "changed\n", "fix: change visible UI")
    result = _check(project, line)
    assert result.returncode == 1 and "stale" in result.stderr, result.stderr
    assert checked in result.stderr and "git revert" not in result.stderr
    historical = _check(project, line, "--commit", checked)
    assert historical.returncode == 0, historical.stderr


def test_unsupported_supervision_layout_points_to_manual_procedure(project):
    result = run_py(project / "scripts/process/live.py", "start", cwd=project)
    assert result.returncode == 2
    assert "manual procedure" in result.stderr
    assert "docs/process/modules/live-preview.md" in result.stderr


def test_accept_can_run_from_a_project_subdirectory(project):
    _work(project)
    result = run_py(project / "scripts/process/live.py", "accept", "--work", "widget", "--plan", REL,
                    "--words", WORDS, cwd=Path(project, "docs"))
    assert result.returncode == 0, result.stderr


def test_accept_help_never_imports_supervisor(project):
    """AC-2b red: old CLI reports a later release for unknown commands."""
    live = project / "scripts/process/live.py"
    write(live.parent, "live_supervise.py", "raise RuntimeError('unavailable Linux API')\n")
    helped = run_py(live, "accept", "--help", cwd=project)
    assert helped.returncode == 0 and "--expected-line" in helped.stdout
    unknown = run_py(live, "restart", cwd=project)
    assert unknown.returncode == 2 and "invalid choice: 'restart'" in unknown.stderr


def test_ordinary_acceptance_and_help_do_not_import_optional_readers(project, monkeypatch):
    """AC-4: these existing entry points remain independent of F and supervision."""
    import builtins

    _work(project)
    real_import = builtins.__import__

    def guard(name, *args, **kwargs):
        assert name not in {"frontend_lane", "live_supervise"}
        return real_import(name, *args, **kwargs)

    monkeypatch.setattr(builtins, "__import__", guard)
    live = load_script(project / "scripts/process/live.py")
    monkeypatch.chdir(project)
    with pytest.raises(SystemExit) as helped:
        live.main(["accept", "--help"])
    assert helped.value.code == 0
    args = ["accept", "--work", "widget", "--plan", REL]
    assert live.main([*args, "--words", WORDS]) == 0
    line = next(row for row in (project / REL).read_text().splitlines() if row.startswith("- LIVE-ACCEPT"))
    _commit_record(project)
    assert live.main([*args, "--check", f"--expected-line={line}"]) == 0
