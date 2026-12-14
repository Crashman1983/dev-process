import datetime as dt
import hashlib
import json
import shlex
import subprocess
import sys
import time

import pytest

from test_train import (
    _branch,
    _git,
    _head_pass,
    _load_train,
    _phases,
    _repo,
    _report,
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
    assert (observation.risk, observation.outcome, observation.changed) == ("critical", "held", False)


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
    critical = RISK_TEXT + "\nA unique draft for the blob cache test.\n"
    copy = RISK_PLAN.replace("-risky.md", "-copy.md")
    _branch(out, "incoming", {RISK_PLAN: critical, copy: critical}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "incoming")
    base = _git(out, "rev-parse", "main").stdout.strip()
    first = _git(out, "rev-parse", "HEAD").stdout.strip()
    _git(out, "commit", "--allow-empty", "-qm", "second reviewed head")
    second = _git(out, "rev-parse", "HEAD").stdout.strip()
    journal = out / ".process-work/journal/incoming.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    journal.write_text("".join(f"REVIEW work={work}-plan {PLAN_REVIEW} base={base} head={head}\n"
                               for work, head in [("risky", first), ("copy", second)]))
    low = critical.replace("risk: critical", "risk: low")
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
    assert sorted(parsed) == sorted([critical, low])
    assert sorted(indexed) == sorted(map(hold.review.readable, [critical, low]))


def test_headless_plan_review_keeps_earlier_risk(render, tmp_path):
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
    assert (observation.risk, observation.reason) == ("critical", "downgrade-unconfirmed")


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


def _hold_commit(out, message):
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", message)
    return _git(out, "rev-parse", "HEAD").stdout.strip()


def _write_pin(out, work, head, *, round_number=1):
    journal = out / ".process-work/journal/pins.md"
    journal.parent.mkdir(parents=True, exist_ok=True)
    base = _git(out, "rev-parse", "main").stdout.strip()
    with journal.open("a") as stream:
        stream.write(f"REVIEW work={work}-plan {PLAN_REVIEW.replace('round=1', f'round={round_number}')} "
                     f"base={base} head={head}\n")


def _confirm_risk(out, work):
    cmd = [sys.executable, str(out / "scripts/process/owner_questions.py"), "confirm",
           work, "--examples", "--risk", "low"]
    preview = subprocess.run(cmd, cwd=out, capture_output=True, text=True, check=True)
    digest = preview.stdout.split("digest: ")[1].strip()
    subprocess.run([*cmd, "--digest", digest], cwd=out, capture_output=True, text=True, check=True)


@pytest.mark.parametrize(("risk", "pin", "outcome"), [
    ("critical", False, "held"),  # AC-1 p1
    ("critical", True, "held"),   # AC-1 p5
    ("elevated", False, "would-hold"),
])
def test_lowered_draft_keeps_history_floor(render, tmp_path, risk, pin, outcome):
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT.replace("risk: critical", f"risk: {risk}")},
            reviewed=False, archive=False)
    _git(out, "checkout", "-q", "risky")
    if pin:
        first = _git(out, "rev-parse", "HEAD").stdout.strip()
        _write_pin(out, "unrelated", first)
    (out / RISK_PLAN).write_text(RISK_TEXT.replace("risk: critical", "risk: low"))
    _hold_commit(out, "lower the draft")
    hold = _hold_module(out)
    row = next(row for row in hold.inspect(out, "HEAD", "main") if row.work == "2026-09-20-risky")
    assert (row.risk, row.outcome, row.reason) == (risk, outcome, "downgrade-unconfirmed")
    _confirm_risk(out, row.work)
    row = next(item for item in hold.inspect(out, "HEAD", "main") if item.work == row.work)
    assert row.outcome == "clear"


@pytest.mark.parametrize("restore_instead_of_delete", [True, False])
def test_history_only_stem_is_evaluated(render, tmp_path, restore_instead_of_delete):
    """AC-2: a restored base or absent-at-both-ends draft is still evaluated."""
    out = _risk_repo(render, tmp_path)
    low = RISK_TEXT.replace("risk: critical", "risk: low")
    plan = out / RISK_PLAN
    plan.parent.mkdir(parents=True, exist_ok=True)
    if restore_instead_of_delete:
        plan.write_text(low)
        _hold_commit(out, "base plan")
    _git(out, "checkout", "-qb", "risky")
    plan.write_text(RISK_TEXT)
    _hold_commit(out, "raise the risk")
    if restore_instead_of_delete:
        plan.write_text(low)
    else:
        plan.unlink()
    _hold_commit(out, "restore the original tree")
    hold = _hold_module(out)
    row, = hold.inspect(out, "HEAD", "main")
    assert (row.outcome, row.changed) == ("held", False)
    assert row.reason == ("downgrade-unconfirmed" if restore_instead_of_delete else "plan-deleted")
    if restore_instead_of_delete:
        _confirm_risk(out, row.work)
        assert hold.status(out, "HEAD", "main") == []


@pytest.mark.parametrize("rename", [False, True])
def test_deleted_or_renamed_plan_stays_held_until_restored_and_confirmed(render, tmp_path, rename):
    """AC-6 (p2b, p6, p7): removal does not erase the floor or create an owner exit."""
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "risky")
    plan = out / RISK_PLAN
    low = RISK_TEXT.replace("risk: critical", "risk: low")
    plan.unlink()
    if rename:
        plan.with_name("another-plan.md").write_text(low.replace("issue: #7", "issue: #8"))
    _hold_commit(out, "remove critical plan")
    hold = _hold_module(out)
    row, = [row for row in hold.inspect(out, "HEAD", "main") if row.outcome == "held"]
    assert row.reason == "plan-deleted"
    assert "restore" in hold.blocker(row) and "confirm --risk" in hold.blocker(row)
    plan.write_text(low)
    _hold_commit(out, "restore the plan with lower risk")
    assert [row.reason for row in hold.status(out, "HEAD", "main")] == ["downgrade-unconfirmed"]
    _confirm_risk(out, row.work)
    assert hold.status(out, "HEAD", "main") == []


def test_unset_downgrade_explains_how_to_confirm(render, tmp_path):
    """AC-6 (p7b): an unset draft must first commit a risk declaration."""
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "risky")
    (out / RISK_PLAN).write_text(RISK_TEXT.replace("risk: critical\n", ""))
    _hold_commit(out, "remove the risk header")
    hold = _hold_module(out)
    row, = hold.inspect(out, "HEAD", "main")
    assert row.reason == "downgrade-unconfirmed"
    assert "commit a risk: line" in hold.blocker(row) and "confirm --risk" in hold.blocker(row)
    result = subprocess.run(
        [sys.executable, str(out / "scripts/process/owner_questions.py"), "confirm", row.work, "--examples",
         "--risk", "low"], cwd=out, capture_output=True, text=True,
    )
    assert result.returncode != 0 and "needs one valid risk declaration" in result.stderr


@pytest.mark.parametrize("shape", ["squashed", "pathless", "newer-readable"])
def test_missing_pin_holds_its_work(render, tmp_path, shape):
    """AC-3: neither a surviving plan nor a newer round can substitute for the pinned object."""
    out = _risk_repo(render, tmp_path)
    files = {"payload.txt": "ready\n"} if shape == "pathless" else {
        RISK_PLAN: RISK_TEXT.replace("risk: critical", "risk: low"),
    }
    _branch(out, "risky", files, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "risky")
    tip = _git(out, "rev-parse", "HEAD").stdout.strip()
    head = "1" * 40
    work = "owner/repo#7" if shape == "pathless" else "risky"
    _write_pin(out, work, head)
    if shape == "newer-readable":
        _write_pin(out, work, tip, round_number=2)
    _hold_commit(out, "record reviewed heads")

    hold = _hold_module(out)
    row, = [row for row in hold.inspect(out, "HEAD", "main") if row.outcome == "held"]
    assert (row.work, row.reason) == (work, "review-head-unreadable")
    assert shlex.join(["confirm", "--missing-pin", head, "--work", work]) in hold.blocker(row)


@pytest.mark.parametrize("source", ["base", "intermediate"])
@pytest.mark.parametrize("rename", [False, True])
def test_pin_after_critical_plan_removal_still_holds(render, tmp_path, source, rename):
    """AC-3/AC-6: a readable pin taken after removal still needs acknowledgement."""
    if source == "base":
        out = render(tmp_path / "holds", {"project_name": "d", "modules": {"speckit": True}})
        _repo(out)
        plan = out / "specs/risky/plan.md"
        renamed = out / "specs/another-plan/plan.md"
    else:
        out = _risk_repo(render, tmp_path)
        plan = out / RISK_PLAN
        renamed = plan.with_name("another-plan.md")
    plan.parent.mkdir(parents=True, exist_ok=True)
    if source == "intermediate":
        _git(out, "checkout", "-qb", "risky")
    plan.write_text(RISK_TEXT)
    _hold_commit(out, "add critical plan")
    if source == "base":
        _git(out, "checkout", "-qb", "risky")
    plan.unlink()
    if rename:
        renamed.parent.mkdir(parents=True, exist_ok=True)
        renamed.write_text(RISK_TEXT.replace("risk: critical\n", ""))
    head = _hold_commit(out, "remove critical plan stem")
    _write_pin(out, "risky", head)
    _hold_commit(out, "pin the tree after the removal")

    hold = _hold_module(out)
    pin = hold.missing_pin(out, "HEAD", "main", "risky", head)
    assert pin.reason == "review-head-plan-missing"
    assert any((row.work, row.reason) == ("risky", pin.reason) for row in hold.status(out, "HEAD", "main"))


@pytest.mark.parametrize("risk", ["", "risk: low\n", "risk: elevated\n"])
def test_renamed_noncritical_plan_with_pin_boards(render, tmp_path, risk):
    """AC-3/AC-7: a pin taken after a noncritical rename adds no hold or owner exit."""
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT.replace("risk: critical\n", risk),
                          "src/work.py": "pass\n"}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "risky")
    plan = out / RISK_PLAN
    plan.rename(plan.with_name("another-plan.md"))
    head = _hold_commit(out, "rename noncritical plan")
    _write_pin(out, "risky", head)
    journal = out / ".process-work/journal/pins.md"
    with journal.open("a") as stream:
        stream.write(_head_pass(out, "7", head))
    _hold_commit(out, "record plan and code reviews")
    _git(out, "checkout", "-q", "main")
    _report(out, "risky")

    result = _train(out, "plan", "--json")
    assert result.returncode == 0, result.stderr
    candidate, = json.loads(result.stdout)["candidates"]
    assert candidate["eligible"], candidate["reasons"]
    with pytest.raises(ValueError, match="no longer missing"):
        _hold_module(out).missing_pin(out, "risky", "main", "risky", head)


@pytest.mark.parametrize(("risk", "other_work"), [
    ("risk: critical", "7"),
    ("risk: unknown", "7"),
    ("risk: low\nrisk: elevated", "7"),
    ("risk: critical", "neighbor"),
])
def test_only_other_pin_head_supplies_risk_for_missing_plan(render, tmp_path, risk, other_work):
    """AC-3/AC-5: a readable pin can establish critical or invalid risk outside the range."""
    out = _risk_repo(render, tmp_path)
    _branch(out, "reviewed", {
        RISK_PLAN: RISK_TEXT.replace("risk: critical", risk),
        ".process-work/plans/neighbor.md": "# Neighbor\n\ntier: 2\n",
    }, reviewed=False, archive=False)
    _git(out, "checkout", "-qb", "risky")
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    _write_pin(out, "risky", head)
    _write_pin(out, other_work, _git(out, "rev-parse", "reviewed").stdout.strip(), round_number=2)
    _hold_commit(out, "keep pins from both trees")

    hold = _hold_module(out)
    assert hold.missing_pin(out, "HEAD", "main", "risky", head).reason == "review-head-plan-missing"


def test_unchanged_base_plan_supplies_risk_for_missing_plan(render, tmp_path):
    """AC-3: a pin can predate an unchanged critical plan at the fork base."""
    out = _risk_repo(render, tmp_path)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    plan = out / RISK_PLAN
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(RISK_TEXT)
    _hold_commit(out, "add critical plan to main")
    _git(out, "checkout", "-qb", "risky")
    _write_pin(out, "risky", head)
    _hold_commit(out, "record earlier reviewed head")

    hold = _hold_module(out)
    assert hold.missing_pin(out, "HEAD", "main", "risky", head).reason == "review-head-plan-missing"


def test_base_alias_holds_despite_riskless_archive_stem(render, tmp_path):
    """AC-3: a risk-less archived plan cannot shadow a critical base alias."""
    out = _risk_repo(render, tmp_path)
    head = _git(out, "rev-parse", "HEAD").stdout.strip()
    plan = out / RISK_PLAN
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(RISK_TEXT)
    plan.with_name("risky.md").write_text("# Retired plan\n\ntier: 2\n")
    _hold_commit(out, "add plans to main")
    _git(out, "checkout", "-qb", "risky")
    _write_pin(out, "risky", head)
    _hold_commit(out, "record earlier reviewed head")

    row, = _hold_module(out).status(out, "HEAD", "main")
    assert (row.work, row.reason) == ("risky", "review-head-plan-missing")


def test_other_pin_alias_holds_despite_riskless_spec_stem(render, tmp_path):
    """AC-3/AC-5: a risk-less Spec Kit plan cannot shadow another pin's critical alias."""
    out = render(tmp_path / "holds", {"project_name": "d", "modules": {"speckit": True}})
    _repo(out)
    _branch(out, "reviewed", {
        RISK_PLAN: RISK_TEXT,
        ".process-work/plans/neighbor.md": "# Neighbor\n\ntier: 2\n",
    }, reviewed=False, archive=False)
    _branch(out, "risky", {"specs/risky/plan.md": "# Risky\n\ntier: 2\n"},
            reviewed=False, archive=False)
    _git(out, "checkout", "-q", "risky")
    head = _git(out, "rev-parse", "main").stdout.strip()
    _write_pin(out, "risky", head)
    _write_pin(out, "neighbor", _git(out, "rev-parse", "reviewed").stdout.strip(), round_number=2)
    _hold_commit(out, "keep pins from both trees")

    held = {(row.work, row.reason) for row in _hold_module(out).status(out, "HEAD", "main")}
    assert ("risky", "review-head-plan-missing") in held


@pytest.mark.parametrize("fresh_clone", [False, True], ids=["readable", "fresh-clone"])
@pytest.mark.parametrize("change", ["delete", "rename", "lower"])
@pytest.mark.parametrize("speckit", [False, True], ids=["archive", "speckit"])
def test_squash_after_review_keeps_risk_from_pin_history(render, tmp_path, change, fresh_clone, speckit):
    """AC-1/AC-3/AC-5/AC-6: the REVIEW line survives a post-review squash."""
    if speckit:
        out = render(tmp_path / "holds", {"project_name": "d", "modules": {"speckit": True}})
        _repo(out)
        rel = "specs/2026-09-20-risky/plan.md"
        renamed = out / "specs/another-plan/plan.md"
    else:
        out = _risk_repo(render, tmp_path)
        rel = RISK_PLAN
        renamed = (out / rel).with_name("another-plan.md")
    _branch(out, "risky", {rel: RISK_TEXT}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "risky")
    plan = out / rel
    if change == "lower":
        plan.write_text(RISK_TEXT.replace("risk: critical", "risk: low"))
    else:
        plan.unlink()
        if change == "rename":
            renamed.parent.mkdir(parents=True, exist_ok=True)
            renamed.write_text(
                RISK_TEXT.replace("risk: critical\n", "").replace("issue: #7\n", "")
            )
    (out / "payload.txt").write_text("code survives the squash\n")
    head = _hold_commit(out, "change the plan before review")
    _write_pin(out, "risky", head)
    _hold_commit(out, "pin the reviewed head")

    hold = _hold_module(out)
    expected = ("2026-09-20-risky", "downgrade-unconfirmed" if change == "lower" else "plan-deleted")
    assert expected in {(row.work, row.reason) for row in hold.status(out, "HEAD", "main")}
    _git(out, "reset", "-q", "--soft", "main")
    _hold_commit(out, "squash after review")
    if fresh_clone:
        clone = tmp_path / "fresh"
        _git(out, "clone", "-q", "--no-local", "--branch", "risky", str(out), str(clone))
        _git(clone, "branch", "-q", "main", "origin/main")
        out = clone
        expected = ("risky", "review-head-unreadable")

    assert expected in {(row.work, row.reason) for row in hold.status(out, "HEAD", "main")}


@pytest.mark.parametrize("speckit", [False, True], ids=["archive", "speckit"])
def test_squash_after_review_keeps_risk_from_renamed_draft(render, tmp_path, speckit):
    """AC-6: the original draft and the reviewed name share no stem or alias."""
    if speckit:
        out = render(tmp_path / "holds", {"project_name": "d", "modules": {"speckit": True}})
        _repo(out)
        old, new = "specs/draft/plan.md", "specs/reviewed/plan.md"
    else:
        out = _risk_repo(render, tmp_path)
        old, new = RISK_PLAN, ".process-work/plans/archive/reviewed.md"
    _branch(out, "incoming", {old: RISK_TEXT}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "incoming")
    (out / old).unlink()
    (out / new).parent.mkdir(parents=True, exist_ok=True)
    (out / new).write_text(RISK_TEXT.replace("risk: critical", "risk: low").replace("issue: #7", "issue: #9"))
    head = _hold_commit(out, "rename and lower the draft")
    _write_pin(out, "reviewed", head)
    _hold_commit(out, "pin the renamed plan")
    _git(out, "reset", "-q", "--soft", "main")
    _hold_commit(out, "squash after review")

    row, = _hold_module(out).status(out, "HEAD", "main")
    assert (row.work, row.reason) == (("draft" if speckit else "2026-09-20-risky"), "plan-deleted")


_INDEPENDENT_PLAN = ".process-work/plans/archive/wplan.md"
_INDEPENDENT_TEXT = "# Independent work\n\ntier: 2\nissue: #9\n\n## Decisions\n"
_INDEPENDENT_FILES = {_INDEPENDENT_PLAN: _INDEPENDENT_TEXT, "src/work.py": "pass\n"}


@pytest.mark.parametrize("rereview", [False, True], ids=["unstack", "unstack-and-rereview"])
def test_pin_history_ignores_confirmed_unlanded_parent(render, tmp_path, rereview):
    """AC-5/AC-9: an old review of stacked work cannot import its former parent's plan."""
    out = _risk_repo(render, tmp_path)
    files = _confirmed_plan()
    files["tests/test_risky.py"] = "def test_paid():\n    pass\n\ndef test_unpaid():\n    pass\n"
    _branch(out, "parent", files, reviewed=False, archive=False)
    hold = _hold_module(out)
    assert hold.status(out, "parent", "main") == []
    _branch(out, "incoming", _INDEPENDENT_FILES, reviewed=False, archive=False, start="parent")
    _git(out, "checkout", "-q", "incoming")
    _write_pin(out, "wplan", _git(out, "rev-parse", "HEAD").stdout.strip())
    _hold_commit(out, "pin the stacked work")
    _git(out, "rebase", "-q", "--onto", "main", "parent", "incoming")
    if rereview:
        _write_pin(out, "wplan", _git(out, "rev-parse", "HEAD").stdout.strip(), round_number=2)
        _hold_commit(out, "pin the unstacked work again")

    assert hold.status(out, "HEAD", "main") == []


@pytest.mark.parametrize("delete_unrelated", [False, True], ids=["shared-review", "unrelated-branch"])
def test_pin_history_ignores_other_stories_on_review_branch(render, tmp_path, delete_unrelated):
    """AC-9: even a simultaneous delete and add can concern two different stories."""
    out = _risk_repo(render, tmp_path)
    files = {RISK_PLAN: RISK_TEXT}
    if not delete_unrelated:
        files.update(_INDEPENDENT_FILES)
    _branch(out, "reviewed", files, reviewed=False, archive=False)
    if delete_unrelated:
        _git(out, "checkout", "-q", "reviewed")
        (out / RISK_PLAN).unlink()
        (out / _INDEPENDENT_PLAN).write_text(_INDEPENDENT_TEXT)
        _hold_commit(out, "drop one plan and draft independent work")
    _branch(out, "incoming", _INDEPENDENT_FILES, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "incoming")
    _write_pin(out, "wplan", _git(out, "rev-parse", "reviewed").stdout.strip())
    _hold_commit(out, "pin the plan from the review branch")

    assert _hold_module(out).status(out, "HEAD", "main") == []


def test_pin_history_ignores_other_stories_merged_from_main_then_squashed(render, tmp_path):
    """AC-9: an unrelated plan inherited from main counts only while in the incoming range."""
    out = _risk_repo(render, tmp_path)
    fork = _git(out, "rev-parse", "main").stdout.strip()
    _branch(out, "incoming", _INDEPENDENT_FILES, reviewed=False, archive=False)
    plan = out / RISK_PLAN
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(RISK_TEXT)
    _hold_commit(out, "main adds a critical plan")
    plan.unlink()
    _hold_commit(out, "main drops the critical plan")
    _git(out, "checkout", "-q", "incoming")
    _git(out, "merge", "-q", "--no-edit", "main")
    _write_pin(out, "wplan", _git(out, "rev-parse", "HEAD").stdout.strip())
    _hold_commit(out, "pin after the merge from main")
    _git(out, "reset", "-q", "--soft", fork)
    _hold_commit(out, "squash onto the original fork")

    assert _hold_module(out).status(out, "HEAD", "main") == []


def test_missing_head_readable_again_uses_max_rule(render, tmp_path):
    """AC-5, H2#1/#2: fetch the pre-squash tree after acknowledging its pin."""
    source = _risk_repo(render, tmp_path)
    out = tmp_path / "squashed"
    _git(source, "clone", "-q", "--no-local", str(source), str(out))
    _git(out, "config", "user.name", "Owner")
    _git(out, "config", "user.email", "owner@example.test")
    _branch(source, "before-squash", {RISK_PLAN: RISK_TEXT}, reviewed=False, archive=False)
    head = _git(source, "rev-parse", "before-squash").stdout.strip()
    _git(out, "checkout", "-qb", "risky")
    _write_pin(out, "risky", head)
    _hold_commit(out, "keep only the pin in the squash")
    hold = _hold_module(out)
    assert [row.reason for row in hold.status(out, "HEAD", "main")] == ["review-head-unreadable"]
    cmd = [sys.executable, str(out / "scripts/process/owner_questions.py"), "confirm",
           "--missing-pin", head, "--work", "risky"]
    preview = subprocess.run(cmd, cwd=out, capture_output=True, text=True, check=True)
    subprocess.run([*cmd, "--digest", preview.stdout.split("digest: ")[1].strip()],
                   cwd=out, capture_output=True, text=True, check=True)
    assert hold.status(out, "HEAD", "main") == []
    _git(out, "fetch", "-q", str(source), "before-squash")
    assert hold.status(out, "HEAD", "main") == [
        hold.Hold("2026-09-20-risky", 7, "plan-deleted"),
    ]


def test_rebased_pin_uses_its_own_tree_and_alias(render, tmp_path):
    """P2/p3a/p7: a retained pin recovers the floor and an owner can confirm the downgrade."""
    out = _risk_repo(render, tmp_path)
    _branch(out, "reviewed", {RISK_PLAN: RISK_TEXT}, reviewed=False, archive=False)
    head = _git(out, "rev-parse", "reviewed").stdout.strip()
    low = RISK_TEXT.replace("risk: critical", "risk: low")
    _branch(out, "incoming", {RISK_PLAN: low}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "incoming")
    _write_pin(out, "7", head)
    _write_pin(out, "2026-09-20-risky", _git(out, "rev-parse", "HEAD").stdout.strip(), round_number=2)
    _hold_commit(out, "retain both reviews after the squash")
    hold = _hold_module(out)
    assert [row.reason for row in hold.status(out, "HEAD", "main")] == ["downgrade-unconfirmed"]
    _confirm_risk(out, "2026-09-20-risky")
    assert hold.status(out, "HEAD", "main") == []


@pytest.mark.parametrize("declaration", [
    "risk: critical\nrisk: low", "Risk: Low", "**Risk:** low",
    "risk: low  <!-- note -->", "## Notes\n\nrisk: critical",
])
def test_reviewed_risk_header_spellings_stay_held(render, tmp_path, declaration):
    """P4/p4b: conflicting declarations and a declaration in the body cannot clear a hold."""
    out = _risk_repo(render, tmp_path)
    _branch(out, "risky", {RISK_PLAN: RISK_TEXT}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "risky")
    _write_pin(out, "risky", _git(out, "rev-parse", "HEAD").stdout.strip())
    (out / RISK_PLAN).write_text(RISK_TEXT.replace("risk: critical", declaration))
    _hold_commit(out, "edit the risk header")
    assert _hold_module(out).status(out, "HEAD", "main")


@pytest.mark.parametrize("unrelated", ["replacement", "duplicate"])
def test_unrelated_bad_plans_do_not_hold_pinned_work(render, tmp_path, unrelated, monkeypatch):
    out = _risk_repo(render, tmp_path)
    old = ".process-work/plans/2026-09-21-old.md"
    archived = old.replace("/plans/", "/plans/archive/")
    broken = {archived: "# Old\n\nrisk: low\n\nBad � text\n"}
    if unrelated == "duplicate":
        broken = {old: "# Old\n\nrisk: low\n", archived: "# Copy\n\nrisk: critical\n"}
    for rel, text in broken.items():
        path = out / rel
        path.parent.mkdir(parents=True, exist_ok=True)
        path.write_text(text)
    _hold_commit(out, "add unrelated plans on main")
    low = RISK_TEXT.replace("risk: critical", "risk: low")
    _branch(out, "incoming", {RISK_PLAN: low}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "incoming")
    _write_pin(out, "2026-09-20-risky", _git(out, "rev-parse", "HEAD").stdout.strip())
    _hold_commit(out, "pin a named plan")
    hold = _hold_module(out)
    listings = []
    entries = hold._entries

    def track_tree(*args):
        listings.append(args)
        return entries(*args)

    monkeypatch.setattr(hold, "_entries", track_tree)
    assert [(row.work, row.outcome) for row in hold.inspect(out, "HEAD", "main")] == [
        ("2026-09-20-risky", "clear"),
    ]
    assert [homes for _, _, *homes in listings] == [[hold.review.PLANS_ACTIVE]]


@pytest.mark.parametrize("work", ["2026-09-20-risky", "risky", "#7"])
def test_unreadable_matching_plan_at_pinned_head_holds(render, tmp_path, work):
    out = _risk_repo(render, tmp_path)
    _branch(out, "reviewed", {RISK_PLAN: RISK_TEXT + "\nBad � text\n"},
            reviewed=False, archive=False)
    head = _git(out, "rev-parse", "reviewed").stdout.strip()
    _branch(out, "incoming", {"payload.txt": "payload\n"}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "incoming")
    _write_pin(out, work, head)
    _hold_commit(out, "retain a review of the unreadable plan")
    row, = _hold_module(out).inspect(out, "HEAD", "main")
    assert (row.outcome, row.reason) == ("held", "plan-unreadable")


def test_unreadable_nested_archive_copy_of_pinned_stem_holds(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    nested = RISK_PLAN.replace("/archive/", "/archive/retired/")
    low = RISK_TEXT.replace("risk: critical", "risk: low")
    _branch(out, "reviewed", {RISK_PLAN: low, nested: low + "\nBad � text\n"},
            reviewed=False, archive=False)
    head = _git(out, "rev-parse", "reviewed").stdout.strip()
    _branch(out, "incoming", {"payload.txt": "payload\n"}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "incoming")
    _write_pin(out, "2026-09-20-risky", head)
    _hold_commit(out, "retain a review with an unreadable copy of the named plan")
    assert [(row.outcome, row.reason) for row in _hold_module(out).inspect(out, "HEAD", "main")] == [
        ("held", "plan-unreadable"),
    ]


@pytest.mark.parametrize("same_tree", [False, True])
def test_alias_fallback_parses_each_tree_once(render, tmp_path, monkeypatch, same_tree):
    out = _risk_repo(render, tmp_path)
    _git(out, "checkout", "-qb", "reviewed")
    archive = out / ".process-work/plans/archive"
    archive.mkdir(parents=True, exist_ok=True)
    label = "shared tree" if same_tree else "distinct trees"
    for i in range(1500):
        (archive / f"retired-{i}.md").write_text(f"# Retired {i} ({label})\n\nissue: #{i + 1}\nrisk: critical\n")
    first = _hold_commit(out, "import archived plans")
    if same_tree:
        _git(out, "commit", "--allow-empty", "-qm", "second head with the same tree")
    else:
        (out / "payload.txt").write_text("a different tree shares the archive\n")
        _hold_commit(out, "second head with a different tree")
    second = _git(out, "rev-parse", "HEAD").stdout.strip()
    trees = {_git(out, "rev-parse", f"{head}^{{tree}}").stdout.strip() for head in (first, second)}

    _git(out, "checkout", "-qb", "incoming", "main")
    _write_pin(out, "1500", first)
    _write_pin(out, "1500", second, round_number=2)
    tip = _hold_commit(out, "retain both alias pins")
    _git(out, "commit", "--allow-empty", "-qm", "recheck at another tip")
    hold = _hold_module(out)
    parse = hold.parse_plan
    parsed = []
    listings = []
    ranges = []
    entries = hold._entries
    range_versions = hold._range_versions

    def count_parse(rel, text):
        parsed.append(text)
        return parse(rel, text)

    def count_list(root, tree):
        listings.append(tree)
        return entries(root, tree)

    def count_range(root, head, base, **kwargs):
        ranges.append(head)
        return range_versions(root, head, base, **kwargs)

    monkeypatch.setattr(hold, "parse_plan", count_parse)
    monkeypatch.setattr(hold, "_entries", count_list)
    monkeypatch.setattr(hold, "_range_versions", count_range)
    for ref in (tip, "HEAD"):
        row, = hold.inspect(out, ref, "main")
        assert (row.work, row.outcome, row.reason) == ("retired-1499", "held", "plan-deleted")
        assert len(parsed) == len(set(parsed)) == 1500
        assert len(listings) == len(trees) and set(listings) == trees
        assert ranges.count(first) == ranges.count(second) == 1


@pytest.mark.parametrize("main_lowers_risk", [False, True])
def test_merging_main_evaluates_inherited_plan_version(render, tmp_path, main_lowers_risk):
    out = _risk_repo(render, tmp_path)
    _branch(out, "incoming", {"payload.txt": "payload\n"}, reviewed=False, archive=False)
    plan = out / RISK_PLAN
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(RISK_TEXT)
    _hold_commit(out, "main adds a critical plan")
    if main_lowers_risk:
        plan.write_text(RISK_TEXT.replace("risk: critical", "risk: low"))
        _hold_commit(out, "main lowers the plan")
    _git(out, "checkout", "-q", "incoming")
    _git(out, "merge", "-q", "--no-edit", "main")
    holds = _hold_module(out).status(out, "HEAD", "main")
    # Main is the range base. Its older critical version precedes the base in the lowered case.
    expected = [] if main_lowers_risk else [("2026-09-20-risky", "unconfirmed")]
    assert [(row.work, row.reason) for row in holds] == expected


@pytest.mark.parametrize("merge_diff", [None, "combined"], ids=["default", "combined"])
def test_merge_restoring_critical_plan_from_before_fork_keeps_history_floor(render, tmp_path, merge_diff):
    out = _risk_repo(render, tmp_path)
    if merge_diff:
        _git(out, "config", "log.diffMerges", merge_diff)
    plan = out / RISK_PLAN
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(RISK_TEXT)
    critical = _hold_commit(out, "add critical plan on main")
    plan.unlink()
    _hold_commit(out, "delete critical plan before the fork")
    _branch(out, "incoming", {"payload.txt": "payload\n"}, reviewed=False, archive=False)
    _git(out, "checkout", "-q", "incoming")

    # Porcelain treats this ancestor as already merged. Build a merge that restores its plan.
    _git(out, "checkout", critical, "--", RISK_PLAN)
    tree = _git(out, "write-tree").stdout.strip()
    merge = _git(out, "commit-tree", tree, "-p", "HEAD", "-p", critical,
                 "-m", "merge ancestor with its critical plan").stdout.strip()
    _git(out, "reset", "-q", "--hard", merge)
    plan.write_text(RISK_TEXT.replace("risk: critical", "risk: low"))
    _hold_commit(out, "lower plan after merge")

    row, = _hold_module(out).status(out, "HEAD", "main")
    assert (row.work, row.reason) == ("2026-09-20-risky", "downgrade-unconfirmed")


def test_merge_of_critical_orphan_root_keeps_history_floor_with_show_root_disabled(render, tmp_path):
    out = _risk_repo(render, tmp_path)
    _git(out, "config", "log.showRoot", "false")
    _git(out, "checkout", "-q", "--orphan", "orphan")
    plan = out / RISK_PLAN
    plan.parent.mkdir(parents=True, exist_ok=True)
    plan.write_text(RISK_TEXT)
    _hold_commit(out, "orphan root adds critical plan")
    _git(out, "checkout", "-q", "-b", "incoming", "main")
    _git(out, "merge", "-q", "--no-edit", "--allow-unrelated-histories", "orphan")
    plan.write_text(RISK_TEXT.replace("risk: critical", "risk: low"))
    _hold_commit(out, "lower plan after orphan merge")

    row, = _hold_module(out).status(out, "HEAD", "main")
    assert (row.work, row.reason) == ("2026-09-20-risky", "downgrade-unconfirmed")
