import datetime as dt
import hashlib
import json
import subprocess
import sys
import time

import pytest

from test_train import (
    _branch,
    _git,
    _load_train,
    _phases,
    _repo,
    _run_in_process,
    _states_of,
    _train,
    _with_origin,
)


@pytest.fixture
def train_with_failed_hold_check(render, tmp_path, monkeypatch):
    out = render(tmp_path / "repo", {"project_name": "d", "modules": {}})
    _repo(out)
    origin = _with_origin(out, tmp_path)
    _branch(out, "alpha", {"src/BROKEN": "x\n"})
    _branch(out, "beta", {"src/b.py": "b\n"})
    train = _load_train(out)

    def fail_hold_check(root, seen):
        raise RuntimeError("hold check failed")

    monkeypatch.setattr(train._tower, "held_since", fail_hold_check)
    return train, out, origin


def _run_until_failed_hold_check(train, out):
    suite = "test ! -e src/BROKEN"
    with pytest.raises(RuntimeError, match="^hold check failed$"):
        _run_in_process(train, out, push=True, suite=suite, retry=suite)


def _blocked_reports(train, out):
    return [row for row in _states_of(train, out) if row[1] == "blocked"]


def test_a_failed_hold_check_still_reports_the_offender(train_with_failed_hold_check):
    train, out, _origin = train_with_failed_hold_check

    _run_until_failed_hold_check(train, out)

    stamp = _phases(out)[-1]["stamp"]
    blocked = _blocked_reports(train, out)
    assert blocked == [("alpha", "blocked", f"dropped from train {stamp}: red with it aboard")]


def test_a_failed_hold_check_pushes_nothing(train_with_failed_hold_check):
    train, out, origin = train_with_failed_hold_check
    local_before = _git(out, "rev-parse", "refs/heads/main").stdout
    origin_before = _git(origin, "rev-parse", "refs/heads/main").stdout

    _run_until_failed_hold_check(train, out)

    assert _git(origin, "rev-parse", "refs/heads/main").stdout == origin_before
    assert _git(out, "rev-parse", "refs/heads/main").stdout == local_before


def test_a_failed_hold_check_reports_no_conflicted_passenger(train_with_failed_hold_check):
    train, out, _origin = train_with_failed_hold_check
    _branch(out, "gamma", {"src/b.py": "conflicts with beta\n"})

    _run_until_failed_hold_check(train, out)

    stamp = _phases(out)[-1]["stamp"]
    log = (out / f".git/process-train/{stamp}.log").read_text(encoding="utf-8")
    assert "conflict: gamma dropped" in log
    blocked = _blocked_reports(train, out)
    assert blocked == [("alpha", "blocked", f"dropped from train {stamp}: red with it aboard")]


def test_an_environment_red_hold_check_reports_the_offender_once(train_with_failed_hold_check, monkeypatch):
    train, out, _origin = train_with_failed_hold_check

    def fail_hold_check(root, seen):
        raise train.EnvironmentRed("hold check failed")

    monkeypatch.setattr(train._tower, "held_since", fail_hold_check)

    suite = "test ! -e src/BROKEN"
    assert _run_in_process(train, out, push=True, suite=suite, retry=suite) == 1

    phase = _phases(out)[-1]
    assert phase["result"] == "environment"
    stamp = phase["stamp"]
    blocked = _blocked_reports(train, out)
    assert blocked == [("alpha", "blocked", f"dropped from train {stamp}: red with it aboard")]


RISK_PLAN = ".process-work/plans/archive/2026-09-20-risky.md"
PLAN_REVIEW = "tier=2 reviewer=fresh model=cross independence=bundle,non-implementing verdict=pass round=1"
RISK_TEXT = """# Risky

tier: 2
issue: #7
risk: critical

## Owner examples

- EX-1: cancel a paid order → retain its receipt
- EX-2: cancel an unpaid order → release its reservation
"""


def _risk_repo(render, tmp_path):
    out = render(tmp_path / "holds", {"project_name": "d", "modules": {}})
    _repo(out)
    return out


def _hold_module(out):
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import critical_hold
    except ModuleNotFoundError as exc:
        pytest.fail(str(exc))
    finally:
        sys.path.pop(0)
    return critical_hold


def test_unconfirmed_critical_is_held(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    result = _train(out, "plan", "--json")
    assert result.returncode == 0, result.stderr
    candidate, = json.loads(result.stdout)["candidates"]
    assert not candidate["eligible"]
    assert any("critical hold" in reason and "unconfirmed" in reason
               for reason in candidate["reasons"])


def test_a_later_round_reading_a_lower_risk_stays_held(render, tmp_path):
    """Round 1 reviewed the plan at `critical`, round 2 at `low`: still a downgrade the owner
    has not confirmed, never a release of the hold (downstream #3312 plan review)."""
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal/2026-09-20-risky.md"
    first = _git(out, "rev-parse", "HEAD").stdout.strip()
    journal.write_text(journal.read_text() +
                       f"REVIEW work=risky-plan tier=2 reviewer=fresh model=cross "
                       f"independence=bundle,non-implementing verdict=block round=1 base={base} head={first}\n")
    (out / RISK_PLAN).write_text(RISK_TEXT.replace("risk: critical", "risk: low"))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "lower the risk between plan review rounds")
    second = _git(out, "rev-parse", "HEAD").stdout.strip()
    journal.write_text(journal.read_text() +
                       f"REVIEW work=risky-plan tier=2 reviewer=fresh model=cross "
                       f"independence=bundle,non-implementing verdict=pass round=2 base={base} head={second}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "record plan review round 2")
    holds = _hold_module(out).status(out, "HEAD", base)
    assert [h.reason for h in holds] == ["downgrade-unconfirmed"], holds
    _git(out, "checkout", "-q", "main")


@pytest.mark.parametrize("change", ["risk: low", "", None])
def test_downgrade_after_review_held(render, tmp_path, change):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal/2026-09-20-risky.md"
    journal.write_text(journal.read_text() +
                       f"REVIEW work=risky-plan tier=2 reviewer=fresh model=cross "
                       f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")
    plan = out / RISK_PLAN
    if change is None:
        plan.unlink()
        (plan.parent / "other.md").write_text("# Another cleared work\n\ntier: 1\nissue: #8\n")
    else:
        plan.write_text(RISK_TEXT.replace("risk: critical", change))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "change risk after plan review")
    checked = _git(out, "rev-parse", "HEAD").stdout.strip()
    expected = "plan-deleted" if change is None else "downgrade-unconfirmed"
    finish = subprocess.run(
        [sys.executable, str(out / "scripts/process/finish.py"), "."],
        cwd=out, capture_output=True, text=True,
    )
    _git(out, "checkout", "-q", "main")

    assert [(h.work, h.issue, h.reason) for h in _hold_module(out).status(out, checked, base)] == [
        ("2026-09-20-risky", 7, expected)]
    result = _train(out, "plan", "--json")
    candidate, = json.loads(result.stdout)["candidates"]
    assert not candidate["eligible"]
    assert any(expected in reason for reason in candidate["reasons"])
    assert finish.returncode == 1 and expected in finish.stdout


def test_elevated_is_shadow_only(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT.replace("risk: critical", "risk: elevated")}, archive=False)
    hold = _hold_module(out)
    observation, = hold.inspect(out, "risky", "main")
    assert observation.outcome == "would-hold"
    train = _load_train(out)
    assert _run_in_process(train, out, push=False, keep_branches=True) == 0
    assert _git(out, "merge-base", "--is-ancestor", "risky", "main").returncode == 0


@pytest.mark.parametrize("risk", ["risk: low", ""])
def test_low_and_unset_unchanged(render, tmp_path, risk):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT.replace("risk: critical", risk)}, archive=False)
    observation, = _hold_module(out).inspect(out, "risky", "main")
    assert observation.outcome == "clear"
    train = _load_train(out)
    assert _run_in_process(train, out, push=False, keep_branches=True) == 0
    assert _git(out, "merge-base", "--is-ancestor", "risky", "main").returncode == 0


@pytest.mark.parametrize("declaration", ["risk: elevated\nrisk: low", "risk: unknown"])
def test_invalid_or_ambiguous_header_risk_is_held(render, tmp_path, declaration):
    out = _risk_repo(render, tmp_path)
    text = RISK_TEXT.replace("risk: critical", declaration)
    _branch(out, "risky", {RISK_PLAN: text}, archive=False)
    assert [h.reason for h in _hold_module(out).status(out, "risky", "main")] == ["unconfirmed"]
    _assert_form_risk_agrees(out, text, None)


def test_unchanged_legacy_archive_does_not_hold_unrelated_work(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    archive = (out / RISK_PLAN).parent
    archive.mkdir(parents=True, exist_ok=True)
    (archive / "prose.md").write_text("# Legacy\n\ntier: 2\n\n## Review\n\n- Risk: Keine Daten gehen verloren.\n")
    (archive / "headerless.md").write_text("Historische Notizen ohne Kopfzeile.\n")
    (archive / "old-metadata.md").write_text("# Legacy\n\nrisk: unbekannt\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "import legacy plans")
    _branch(out, "incoming", {"src/change.py": "pass\n"})

    assert _hold_module(out).status(out, "incoming", "main") == []
    assert json.loads(_train(out, "plan", "--json").stdout)["candidates"][0]["eligible"]


@pytest.mark.parametrize("line", ["Risk: critical", "- Risk: critical", "**Risk:** critical",
                                  "risk: critical"])
def test_body_risk_prose_is_ignored_even_in_a_changed_plan(render, tmp_path, line):
    out = _risk_repo(render, tmp_path)
    text = f"# Incoming\n\ntier: 1\n\n## Review\n\n{line}\n"
    _branch(out, "incoming", {RISK_PLAN: text}, archive=False)
    observation, = _hold_module(out).inspect(out, "incoming", "main")
    assert (observation.risk, observation.outcome) == ("unset", "clear")
    _assert_form_risk_agrees(out, text, None)


def _assert_form_risk_agrees(out, text, risk):
    from _helpers import load_script

    hold = _hold_module(out)
    form = load_script(out / "scripts/process/form.py")
    assert hold.header_risk(text) == risk
    findings = form.contract_findings(RISK_PLAN, text.encode())
    assert any(": form.risk:" in item for item in findings) is (risk is None)


def test_risk_after_header_paragraph_is_held(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    text = "# Incoming\n\ntier: 1\n\nDiscussion follows.\n\nrisk: critical\n"
    _branch(out, "incoming", {RISK_PLAN: text}, archive=False)
    assert [h.reason for h in _hold_module(out).status(out, "incoming", "main")] == ["unconfirmed"]
    _assert_form_risk_agrees(out, text, "critical")


@pytest.mark.parametrize("header", [
    pytest.param("tier: 2\n\nrisk: critical", id="blank-line"),
    pytest.param("Tier: 3\nrisk: critical", id="capitalized-tier"),
    pytest.param("- tier: 3\nrisk: critical", id="bulleted-tier"),
    pytest.param("tier: 3. Explanation\n  continued here.\nrisk: critical", id="continued-tier"),
    pytest.param("tier: 2\n**Risk:** critical", id="bold-risk"),
])
def test_header_risk_variants_are_held(render, tmp_path, header):
    out = _risk_repo(render, tmp_path)
    text = f"# Incoming\n\n{header}\n\n## Review\n"
    _branch(out, "incoming", {RISK_PLAN: text}, archive=False)
    assert [h.reason for h in _hold_module(out).status(out, "incoming", "main")] == ["unconfirmed"]
    _assert_form_risk_agrees(out, text, "critical")


@pytest.mark.parametrize("header,risk", [
    ("risk: low\nrisk: low", None),
    ("risk: low\n- **Risk:** low", None),
    ("-   RiSk : low", "low"),
])
def test_agreeing_and_formatted_header_risk_keeps_its_value(render, tmp_path, header, risk):
    out = _risk_repo(render, tmp_path)
    hold = _hold_module(out)
    text = f"# Incoming\n\ntier: 2\n{header}\n\n## Review\nrisk: critical\n"
    plan = hold.parse_plan(RISK_PLAN, text)

    assert (plan.risk, plan.valid_risk) == ("low", True)
    _assert_form_risk_agrees(out, text, risk)


def test_invalid_formatted_header_risk_cannot_be_confirmed(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    hold = _hold_module(out)
    text = "# Incoming\n\n**Risk:** high\n"
    plan = hold.parse_plan(RISK_PLAN, text)

    assert (plan.risk, plan.valid_risk) == ("critical", False)
    _assert_form_risk_agrees(out, text, None)


def test_review_with_in_range_head_checks_an_unchanged_named_plan(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    (out / RISK_PLAN).parent.mkdir(parents=True, exist_ok=True)
    (out / RISK_PLAN).write_text(RISK_TEXT.replace("risk: critical", "risk: unclear"))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "import the plan")
    _branch(out, "risky", {"src/change.py": "pass\n"}, archive=False)
    _git(out, "checkout", "-q", "risky")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal/2026-09-20-risky.md"
    journal.write_text(journal.read_text() +
                       f"REVIEW work=2026-09-20-risky-plan {PLAN_REVIEW} base={base} head={head}\n")
    _git(out, "commit", "-qam", "review the named work at an incoming head")

    observation, = _hold_module(out).inspect(out, "HEAD", "main")
    assert (observation.risk, observation.outcome, observation.changed) == ("critical", "held", True)


def test_old_review_in_a_touched_shard_does_not_apply_to_the_range(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _branch(out, "retired", {RISK_PLAN: RISK_TEXT}, reviewed=False, archive=False)
    head = _git(out, "rev-parse", "retired").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal/shared.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text(f"REVIEW work=risky-plan {PLAN_REVIEW} base={base} head={head}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "import an old review record")
    _branch(out, "incoming", {
        RISK_PLAN: RISK_TEXT.replace("risk: critical", "risk: low"),
        str(journal.relative_to(out)): journal.read_text() + "\nA new note.\n",
    }, reviewed=False, archive=False)

    observation, = _hold_module(out).inspect(out, "incoming", "main")
    assert (observation.risk, observation.outcome) == ("low", "clear")


def test_inspect_reads_only_incoming_blobs_and_memoises_pinned_pair(render, tmp_path, monkeypatch):
    out = _risk_repo(render, tmp_path)
    archive = (out / RISK_PLAN).parent
    archive.mkdir(parents=True, exist_ok=True)
    journal = out / ".process-work/journal"
    journal.mkdir(parents=True, exist_ok=True)
    for i in range(2000):
        (archive / f"retired-{i}.md").write_text(f"# Retired {i}\n")
        (journal / f"retired-{i}.md").write_text(
            f"REVIEW work=retired-{i}-plan {PLAN_REVIEW}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "import synthetic archive")
    _branch(out, "incoming", {RISK_PLAN: RISK_TEXT}, archive=False)
    head = _git(out, "rev-parse", "incoming").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    hold = _hold_module(out)
    blobs = hold.review._blob_texts
    git_pure = hold.review._git_pure
    reads = []
    wide_listings = []

    def read_blobs(root, oids, **kwargs):
        reads.extend(oids)
        return blobs(root, oids, **kwargs)

    def read_git(root, revs, *args):
        if args[:2] == ("ls-tree", "-r"):
            wide_listings.append(args)
        return git_pure(root, revs, *args)

    monkeypatch.setattr(hold.review, "_blob_texts", read_blobs)
    monkeypatch.setattr(hold.review, "_git_pure", read_git)
    start = time.perf_counter()
    first = hold.inspect(out, head, base)
    elapsed = time.perf_counter() - start
    print(f"cold hold inspect with 2000 archived plans and 2000 journal shards: {elapsed:.3f}s")
    assert [row.reason for row in first] == ["unconfirmed"]
    assert not wide_listings
    assert 0 < len(set(reads)) <= 2
    assert elapsed < 2
    reads.clear()
    first.clear()
    assert [row.reason for row in hold.inspect(out, head, base)] == ["unconfirmed"]
    assert reads == []


def test_inspect_parses_each_blob_once_and_preserves_its_plan_aliases(render, tmp_path, monkeypatch):
    out = _risk_repo(render, tmp_path)
    copy = RISK_PLAN.replace("-risky.md", "-copy.md")
    _branch(out, "incoming", {RISK_PLAN: RISK_TEXT, copy: RISK_TEXT}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "incoming")
    base = _git(out, "rev-parse", "main").stdout.strip()
    first = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "commit", "--allow-empty", "-qm", "second reviewed head")
    second = _git(out, "rev-parse", "HEAD").stdout.strip()
    journal = out / ".process-work/journal/incoming.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("".join(f"REVIEW work={work}-plan {PLAN_REVIEW} base={base} head={head}\n"
                               for work, head in [("risky", first), ("copy", second)]))
    low = RISK_TEXT.replace("risk: critical", "risk: low")
    for path in (RISK_PLAN, copy):
        (out / path).write_text(low)
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "record the reviews and lower both risks")

    hold = _hold_module(out)
    parse_plan = hold.parse_plan
    plan_work_ids = hold.review._plan_work_ids
    parsed = []
    indexed = []

    def count_parse(rel, text):
        parsed.append(text)
        return parse_plan(rel, text)

    def count_ids(stem, text, **kwargs):
        indexed.append(text)
        return plan_work_ids(stem, text, **kwargs)

    monkeypatch.setattr(hold, "parse_plan", count_parse)
    monkeypatch.setattr(hold.review, "_plan_work_ids", count_ids)

    assert [(h.work, h.reason) for h in hold.status(out, "HEAD", base)] == [
        ("2026-09-20-copy", "downgrade-unconfirmed"), ("2026-09-20-risky", "downgrade-unconfirmed"),
    ]
    assert len(parsed) == len(indexed) == 2
    assert sorted(parsed) == sorted([RISK_TEXT, low])
    assert sorted(indexed) == sorted(map(hold.review.readable, [RISK_TEXT, low]))


def test_headless_plan_review_does_not_keep_earlier_risk(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    journal = out / ".process-work/journal/2026-09-20-risky.md"
    journal.write_text(journal.read_text() +
                       f"REVIEW work=risky-plan {PLAN_REVIEW}\n")
    _git(out, "commit", "-qam", "legacy review without an object id")
    (out / RISK_PLAN).write_text(RISK_TEXT.replace("risk: critical", "risk: low"))
    _git(out, "commit", "-qam", "lower risk")
    observation, = _hold_module(out).inspect(out, "HEAD", "main")
    assert (observation.risk, observation.outcome) == ("low", "clear")


def test_unexpected_inspection_error_is_a_named_hold(render, tmp_path, monkeypatch):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    hold = _hold_module(out)

    def broken_reader(*_args):
        raise TypeError("malformed evidence shape")

    monkeypatch.setattr(hold, "_reason", broken_reader)
    observation, = hold.inspect(out, "risky", "main")
    assert (observation.outcome, observation.reason) == ("held", "plan-unreadable")
    assert "malformed evidence shape" in hold.blocker(observation)


def test_risk_gate_fails_closed_on_nonregular_plan(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    path = out / RISK_PLAN
    path.unlink()
    path.symlink_to("elsewhere")
    _git(out, "add", "--", RISK_PLAN)
    _git(out, "commit", "-qm", "replace plan with a symlink")
    assert [h.reason for h in _hold_module(out).status(out, "HEAD", "main")] == ["plan-unreadable"]


def _confirmed_plan():
    work = "2026-09-20-risky"
    examples = [line for line in RISK_TEXT.splitlines() if line.startswith("- EX-")]
    digest = hashlib.sha256("\n".join((work, "risk: critical", *examples)).encode()).hexdigest()
    rows = [
        "- AC-1: When a paid order is cancelled, the system shall retain the receipt.",
        "- AC-1: `tests/test_risky.py::test_paid`",
        "- AC-2: When an unpaid order is cancelled, the system shall free the stock.",
        "- AC-2: `tests/test_risky.py::test_unpaid`",
    ]
    seal = hashlib.sha256(("\n".join(rows) + "\n").encode()).hexdigest()[:16]
    sealed = "\n".join(["## Criteria", "", f"<!-- form:criteria v1 seal={seal} -->",
                        *rows, "<!-- /form:criteria -->", ""])
    return {
        RISK_PLAN: RISK_TEXT + "\n" + sealed,
        ".process-work/risky/ac-provenance.json": json.dumps({"work": "risky", "plan": RISK_PLAN, "rows": {
            "AC-1": {"source": "EX-1", "verified": "passed", "kind": "unit"},
            "AC-2": {"source": "EX-2", "verified": "passed", "kind": "unit"},
        }}),
        f"docs/process/confirmations/{work}.json": json.dumps({
            "work": work, "issue": 7, "risk": "critical", "digest": digest,
            "confirmed_at": dt.datetime.now(dt.timezone.utc).isoformat(), "via": "session",
        }),
    }


def test_staging_ex_mapping_rejects_a_broken_seal(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    files = _confirmed_plan()
    files["tests/test_risky.py"] = "def test_paid():\n    pass\n\ndef test_unpaid():\n    pass\n"
    _branch(out, "confirmed", files, archive=False)
    hold = _hold_module(out)
    assert hold.status(out, "confirmed", "main") == []
    _git(out, "checkout", "-q", "confirmed")
    plan = out / RISK_PLAN
    plan.write_text(plan.read_text().replace("shall free the stock", "shall reserve the stock"))
    _git(out, "commit", "-qam", "change the sealed requirement")

    assert [row.reason for row in hold.status(out, "HEAD", "main")] == ["ex-unmapped"]


def test_staging_tree_held_though_tips_clear(render, tmp_path, capsys):
    out = _risk_repo(render, tmp_path)
    test_path = "tests/test_risky.py"
    (out / test_path).parent.mkdir(exist_ok=True)
    (out / test_path).write_text("def test_paid():\n    pass\n\ndef test_unpaid():\n    pass\n")
    _git(out, "add", "--", test_path)
    _git(out, "commit", "-qm", "add reusable tests")
    origin = _with_origin(out, tmp_path)
    base = _git(out, "rev-parse", "main").stdout
    _branch(out, "risky", _confirmed_plan(), archive=False)
    _branch(out, "cleanup", {"src/cleanup.py": "pass\n"}, delete=(test_path,))
    train = _load_train(out)
    board = train.plan(out, min_candidates=1, max_wait_hours=0)
    assert {c["branch"] for c in board["candidates"] if c["eligible"]} == {"risky", "cleanup"}

    assert _run_in_process(train, out, push=True, keep_branches=True) == 1
    assert "ex-unmapped" in capsys.readouterr().err
    assert _git(origin, "rev-parse", "main").stdout == base
    assert _phases(out)[-1]["result"] == "environment"


def test_armed_offer_and_authorize_refuse_unconfirmed_critical(render, tmp_path, monkeypatch):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    train = _load_train(out)
    base = _git(out, "rev-parse", "main").stdout.strip()
    tip = _git(out, "rev-parse", "risky").stdout.strip()
    monkeypatch.setattr(train, "_armed_env_problem", lambda: None)
    monkeypatch.setattr(train, "_armed_origin", lambda _root: "endpoint")
    monkeypatch.setattr(train, "_armed_review_current", lambda *_args: True)
    monkeypatch.setattr(train, "_armed_reports", lambda *_args: ("reports", None))
    monkeypatch.setattr(train, "_armed_staged_problem", lambda *_args: None)
    generation = {"generation": "generation", "endpoint_digest": hashlib.sha256(b"endpoint").hexdigest()}
    monkeypatch.setattr(train, "arm_state", lambda _root: {"state": "armed", **generation})
    context = {
        "home": str(out), "worktree": str(out), "branch": "risky", "tip": base,
        "endpoint": "endpoint", "review": {}, "old": base, "new": tip,
        "report_digest": "reports", **generation,
    }

    assert "unconfirmed" in (train._armed_authorize(context) or "")
    assert "unconfirmed" in (train._armed_veto(out, {}, "risky", tip=tip, base=base) or "")


@pytest.mark.parametrize(("add_phase", "rebase"), [(False, False), (True, False), (False, True)])
def test_new_issue_alias_cannot_hide_a_reviewed_critical_plan(render, tmp_path, add_phase, rebase):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal/2026-09-20-risky.md"
    journal.write_text(journal.read_text() +
                       f"REVIEW work=7-plan tier=2 reviewer=fresh model=cross "
                       f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")
    (out / RISK_PLAN).write_text(RISK_TEXT.replace("risk: critical", "risk: low"))
    if add_phase:
        (out / ".process-work/plans/another-phase.md").write_text("# Another phase\n\nissue: #7\nrisk: low\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "lower earlier risk")
    if rebase:
        _git(out, "checkout", "-q", "main")
        _git(out, "commit", "--allow-empty", "-qm", "advance integration")
        _git(out, "checkout", "-q", "risky")
        _git(out, "rebase", "main")
        base = _git(out, "rev-parse", "main").stdout.strip()
    assert [h.reason for h in _hold_module(out).status(out, "HEAD", base)] == ["downgrade-unconfirmed"]


def test_a_plan_deleted_before_departure_base_is_not_a_new_hold(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, archive=False)
    _git(out, "checkout", "-q", "risky")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    base = _git(out, "rev-parse", "main").stdout.strip()
    journal = out / ".process-work/journal/2026-09-20-risky.md"
    journal.write_text(journal.read_text() +
                       f"REVIEW work=risky-plan tier=2 reviewer=fresh model=cross "
                       f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n")
    (out / RISK_PLAN).unlink()
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "retire plan")
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "--ff-only", "risky")
    _branch(out, "other", {"src/other.py": "pass\n"})
    assert _hold_module(out).status(out, "other", "main") == []
