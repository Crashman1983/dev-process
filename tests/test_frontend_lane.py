"""Pinned frontend lane policy and evidence, exercised against real Git objects."""
import importlib.util
import json
import os
import subprocess
import sys
from datetime import date

import pytest

from _helpers import TEMPLATE_SCRIPTS, commit, git, git_out, init_repo, load_script, run_py, write

CONFIG = "docs/process/testing.local.json"
POLICY = {
    "ui_live_acceptance": True,
    "areas": {"ui": ["frontend/ui/**"]},
    "frontend_lane": {
        "paths": ["frontend/**", "news/**", "docs/**", ".process-work/**"],
        "contract": ["frontend/api/**", "frontend/café.ts"],
        "excluded": ["frontend/auth/**", ".process-work/reviews/widget/after-excluded.png"],
        "suite": "true",
        "screens": ["home", "settings"],
    },
}
_spec = importlib.util.spec_from_file_location("_lane_test_ui", TEMPLATE_SCRIPTS / "ui_evidence.py")
UI = importlib.util.module_from_spec(_spec)
sys.modules[_spec.name] = UI
_spec.loader.exec_module(UI)
ATTEST = TEMPLATE_SCRIPTS / "attest.py"


def lane():
    return load_script(TEMPLATE_SCRIPTS / "frontend_lane.py")


def save(root, message):
    git(root, "add", "-A")
    git(root, "commit", "-qm", message)
    return git_out(root, "rev-parse", "HEAD")


def png(gray):
    return UI.encode_png(8, 8, [bytes((gray, gray, gray, 255)) * 8] * 8)


class Passenger:
    def __init__(self, root, *, policy=None, slug="widget", stem=None,
                 request="REVIEW literally quoted by the owner", fence="~~~~", info=""):
        self.root = root
        self.slug = slug
        self.day = date.today().isoformat()
        self.stem = stem or f"{self.day}-{slug}"
        self.plan = f".process-work/plans/{self.stem}.md"
        self.archive = f".process-work/plans/archive/{self.stem}.md"
        self.evidence = f".process-work/reviews/{slug}"
        self.report = f"{self.evidence}/fast-review-r1.md"
        self.journal = f".process-work/journal/{slug}/{self.day}.md"
        self.base = git_out(root, "rev-parse", "HEAD")
        git(root, "checkout", "-qb", slug)
        self.stub_text = (f"# Try-out {slug}\n\ntier: 1\n\n## Anlass\n\n"
                          f"{fence}{info}\n{request}\n{fence}\n\n## Decisions\n")
        self.stub = commit(root, self.plan, self.stub_text, "try-out stub")
        self.policy = policy or POLICY

    def keep(self, *, product="frontend/ui/widget.css", missing=(), invalid=(), duplicate=False,
             fixture=None):
        write(self.root, product, ".small { font-weight: 600; }\n")
        for i, screen in enumerate(self.policy["frontend_lane"]["screens"]):
            for side, gray in (("before", i * 30 + 1), ("after", i * 30 + 2)):
                name = f"{side}-{screen}"
                if name not in missing:
                    write(self.root, f"{self.evidence}/{name}.png",
                          b"not an image" if name in invalid else png(2 if duplicate else gray))
        if fixture is not None:
            write(self.root, f"{self.evidence}/ui-fixture.json", json.dumps(fixture))
        self.kept = save(self.root, "keep\n\nusability: usable — owner accepted live; stable layout")
        return self.kept

    def accept(self, *, malformed=False):
        after = sorted((self.root / self.evidence).glob("after-*.png"))
        ids = [git_out(self.root, "hash-object", str(path))[:12] for path in after]
        ids = list(dict.fromkeys(ids))
        self.accept_line = UI.live_acceptance_line(self.day, self.kept, ids, "The layout works")
        if malformed:
            self.accept_line = self.accept_line.replace(f"head={self.kept}", f"head={self.stub}")
        self.accepted = commit(self.root, self.plan, self.stub_text + "\n" + self.accept_line + "\n", "accept")
        return self.accepted

    def journal_line(self, **fields):
        record = {"work": self.stem, "tier": 1, "reviewer": "fresh", "model": "gemini-neon",
                  "independence": "non-implementing,bundle", "verdict": "pass", "round": 1,
                  "base": self.base, "head": self.kept} | fields
        return "REVIEW " + " ".join(f"{key}={value}" for key, value in record.items()) + "\n"

    def report_text(self):
        return (f"work: {self.stem}\nphase: code\nround: 1\nreview: pass\n"
                f"artifact: base={self.base} head={self.kept}\n\nReviewed.\n")

    def attest(self, *, real=False, line=None, report=None, suffix=""):
        if report is not False:
            write(self.root, self.report, self.report_text() if report is None else report)
        if real:
            bundle = write(self.root.parent, f"{self.slug}-bundle.md",
                           f"REVIEW_ARTIFACT base={self.base} head={self.kept}\n")
            result = run_py(ATTEST, "--work", self.stem, "--tier", "1", "--reviewer", "fresh",
                            "--model", "gemini-neon", "--independence", "non-implementing,bundle",
                            "--verdict", "pass", "--bundle", str(bundle), "--with", self.report,
                            "--commit", str(self.root), cwd=self.root)
            assert result.returncode == 0, (result.stdout, result.stderr)
            assert (self.root / self.journal).is_file()
            return git_out(self.root, "rev-parse", "HEAD")
        journal = self.root / self.journal
        prefix = journal.read_text() if journal.exists() else f"# {self.day}\n\n"
        write(self.root, self.journal, prefix + (self.journal_line() if line is None else line) + suffix)
        return save(self.root, "attest")

    def stage(self, tip=None):
        tip = tip or git_out(self.root, "rev-parse", "HEAD")
        git(self.root, "checkout", "--detach", self.base)
        git(self.root, "merge", "--no-ff", "--no-commit", tip)
        (self.root / self.archive).parent.mkdir(exist_ok=True)
        git(self.root, "mv", self.plan, self.archive)
        return save(self.root, f"train: merge {self.slug}")


def init_lane(root, policy=POLICY):
    root.mkdir(exist_ok=True)
    write(root, CONFIG, json.dumps(policy))
    write(root, "README", "base\n")
    init_repo(root)


@pytest.fixture
def passenger(tmp_path):
    root = tmp_path / "repo"
    init_lane(root)
    return Passenger(root)


@pytest.mark.parametrize(("glob", "allowed"), [("frontend/", True), ("{root}/foo", False)])
def test_frontend_path_globs_use_the_shared_matcher(glob, allowed):
    """AC-2: a directory glob is bounded, a capture in its first segment is not."""
    config = load_script(TEMPLATE_SCRIPTS / "testing_config.py")
    policy = POLICY["frontend_lane"] | {"paths": [glob]}
    if allowed:
        assert config.parse({"frontend_lane": policy})["frontend_lane"]["paths"] == [glob]
    else:
        with pytest.raises(config.ConfigError):
            config.parse({"frontend_lane": policy})


def test_config_is_validated_at_base(passenger):
    """AC-2: strict opt-in schema and no tip-policy authority."""
    config = load_script(TEMPLATE_SCRIPTS / "testing_config.py")
    assert config.parse(POLICY)["frontend_lane"] == POLICY["frontend_lane"]
    valid = POLICY["frontend_lane"]
    for change in (
        {"unknown": True}, {"screens": []}, {"screens": ["home", "home"]},
        {"screens": ["a/b"]}, {"screens": [".."]}, {"paths": []}, {"paths": ["**/foo"]},
        {"paths": ["front*/foo"]}, {"paths": ["/frontend"]},
        {"paths": ["./frontend/**"]},
        {"paths": ["frontend/../x"]}, {"paths": ["frontend\\x"]}, {"contract": ["api", "api"]},
        {"excluded": []}, {"dependencies": False}, {"suite": "  "},
    ):
        with pytest.raises(config.ConfigError):
            config.parse({"frontend_lane": valid | change})
    for key in valid:
        with pytest.raises(config.ConfigError):
            config.parse({"frontend_lane": {k: v for k, v in valid.items() if k != key}})
    p = passenger
    write(p.root, CONFIG, json.dumps(POLICY | {"frontend_lane": valid | {"contract": ["other"]}}))
    p.keep(product="frontend/api/types.ts")
    ok, reasons = lane().eligibility(p.root, p.base, "HEAD")
    assert not ok and reasons


def test_tip_cannot_opt_in_without_base_policy(tmp_path):
    """AC-2: a valid opt-in at the tip cannot grant the lane."""
    root = tmp_path / "repo"
    init_lane(root, {})
    p = Passenger(root)
    write(root, CONFIG, json.dumps(POLICY))
    p.keep()
    assert lane().eligibility(root, p.base, "HEAD") == (False, ["frontend_lane is not configured at base"])


def test_isolated_lane_cli_resolves_sibling_imports(tmp_path):
    """Neon r4 finding 3: isolated Python does not add the script directory."""
    result = subprocess.run([sys.executable, "-I", str(TEMPLATE_SCRIPTS / "frontend_lane.py"), "--help"],
                            cwd=tmp_path, capture_output=True, text=True)
    assert result.returncode == 0 and "usage:" in result.stdout, result.stderr


def test_real_attestation_binds_fast_review(passenger, monkeypatch):
    """AC-3: the writer's actual output grants only the exact full reviewed artifact."""
    p = passenger
    p.keep()
    p.accept()
    p.attest(real=True)
    assert lane().verdict(p.root, p.base, "HEAD") == (True, [], "true")
    monkeypatch.chdir(p.root)
    assert lane().main(["check"]) == 0
    staged = p.stage()
    assert lane().verdict(p.root, p.base, staged).ok
    for changes in ({"mode": "delta"}, {"base": p.stub}, {"head": p.stub},
                    {"model": "other"}, {"independence": "bundle"}, {"work": p.slug},
                    {"tier": 0}, {"round": 2}):
        git(p.root, "reset", "--hard", p.accepted)
        p.attest(line=p.journal_line(**changes))
        assert not lane().verdict(p.root, p.base, "HEAD").ok, changes
    good = p.report_text()
    for report in (False, good.replace("phase: code", "phase: plan"),
                   good.replace("round: 1", "round: 2"), good.replace("review: pass", "review: block"),
                   good.replace(p.stem, p.slug), good.replace(p.kept, p.stub),
                   good.replace("phase: code", "phase: code\nphase: code"),
                   good.replace("artifact:", f"artifact: base={p.base} head={p.kept}\nartifact:"),
                   good.replace(f"head={p.kept}", f"head={p.kept} head={p.kept}")):
        git(p.root, "reset", "--hard", p.accepted)
        p.attest(report=report)
        assert not lane().verdict(p.root, p.base, "HEAD").ok, report


def test_path_refusals_precede_record_exemptions(passenger):
    """AC-4: refusal wins even with a broad frontend scope or an owned record."""
    p = passenger
    for rel in ("frontend/API/generated.ts", "frontend/cafe\u0301.ts", "frontend/requirements.txt",
                "frontend/uv.lock", "frontend/PACKAGE.JSON", "docs/PROCESS/tool.js",
                "news/ui.md", ".process-work/reviews/widget/after-excluded.png",
                ".PROCESS-WORK/other.js", ".process-work/reviews/other/after-home.png"):
        git(p.root, "reset", "--hard", p.stub)
        write(p.root, rel, png(200) if rel.endswith(".png") else "changed")
        p.keep()
        ok, reasons = lane().eligibility(p.root, p.base, "HEAD")
        assert not ok and any(rel in reason for reason in reasons), (rel, reasons)
    for mode in ("executable", "symlink", "gitlink", "undecodable"):
        git(p.root, "reset", "--hard", p.stub)
        p.keep()
        rel = f"{p.evidence}/after-home.png"
        if mode == "executable":
            git(p.root, "update-index", "--chmod=+x", rel)
        elif mode == "gitlink":
            git(p.root, "update-index", "--add", "--cacheinfo", f"160000,{p.base},frontend/link.ts")
        elif mode == "undecodable":
            path = os.fsencode(p.root) + b"/frontend/invalid-\xff.ts"
            with open(path, "wb") as file:
                file.write(b"changed")
            git(p.root, "add", "-A")
        else:
            (p.root / "frontend/link.ts").symlink_to("ui/widget.css")
            git(p.root, "add", "-A")
        git(p.root, "commit", "-qm", mode)
        assert not lane().eligibility(p.root, p.base, "HEAD")[0], mode
    git(p.root, "checkout", "--detach", p.base)
    base = commit(p.root, "frontend/api/original.ts", "export {}\n", "base API")
    renamed = Passenger(p.root, slug="renamed")
    (p.root / "frontend/ui").mkdir()
    git(p.root, "mv", "frontend/api/original.ts", "frontend/ui/original.ts")
    renamed.keep()
    assert not lane().eligibility(p.root, base, "HEAD")[0]


def test_project_dependency_input_is_excluded(tmp_path):
    """AC-2/4: a base dependency glob wins over an admitted frontend format."""
    root = tmp_path / "repo"
    policy = POLICY | {"frontend_lane": POLICY["frontend_lane"] | {
        "dependencies": ["frontend/deps.ts"],
    }}
    init_lane(root, policy)
    p = Passenger(root, policy=policy)
    p.keep(product="frontend/Deps.ts")
    assert lane().eligibility(root, p.base, p.kept) == (
        False, ["frontend/Deps.ts: excluded by base policy"],
    )


@pytest.mark.parametrize("rel", ["NEWS.md", "NeWs-De.Md", "changelog.md", "CHANGELOG-De.md"])
def test_root_news_and_changelog_are_reserved(passenger, rel):
    """AC-4: top-level news and changelogs are reserved after case folding."""
    p = passenger
    write(p.root, rel, "release notes\n")
    p.keep()
    assert lane().eligibility(p.root, p.base, p.kept) == (
        False, [f"{rel}: outside the work's allowed records"],
    )


def test_removed_or_aliased_block_refuses_lane(tmp_path):
    """AC-5: the complete journal change must be one fresh pass plus optional SIZE."""
    root = tmp_path / "repo"
    init_lane(root)
    commit(root, "scripts/process/process_kpis.py", "# telemetry marker\n", "enable telemetry")
    real = Passenger(root, slug="telemetry")
    real.keep()
    real.accept()
    real.attest(real=True)
    assert f"SIZE work={real.stem} round=1" in (root / real.journal).read_text()
    assert lane().verdict(root, real.base, "HEAD").ok
    for index, (prior, suffix, expected) in enumerate((
        ("", "", True), ("# Existing\n\n", "", True), ("# Existing", "", False),
        ("", "SIZE work={stem} round=1 lines=4 files=2\n", True),
        ("", "SIZE work=foreign round=1 lines=4 files=2\n", False),
        ("", "REVIEW-EXCEPTION work=foreign rounds=9\n", False),
        ("", "unrelated text\n", False),
        ("REVIEW work=widget-{i} tier=1 reviewer=a model=gemini-neon independence=bundle,non-implementing verdict=block round=1\n",
         "", False),
    )):
        git(root, "checkout", "main")
        slug = f"widget-{index}"
        day = date.today().isoformat()
        shard = f".process-work/journal/{slug}/{day}.md"
        if prior:
            commit(root, shard, prior.format(i=index), "existing shard")
        p = Passenger(root, slug=slug)
        p.keep()
        p.accept()
        p.attest(suffix=suffix.format(stem=p.stem))
        assert lane().verdict(root, p.base, "HEAD").ok is expected
    git(root, "checkout", "main")
    p = Passenger(root, slug="discarded")
    p.keep()
    p.accept()
    p.attest(line=p.journal_line(verdict="block"))
    (root / p.journal).unlink()
    save(root, "strip journal")
    p.attest()
    assert not lane().verdict(root, p.base, "HEAD").ok


def test_journal_rejects_non_lf_markdown_line_boundaries(passenger):
    """AC-5: the shared reader must not see an extra record in the one REVIEW line."""
    p = passenger
    p.keep()
    p.accept()
    p.attest(line=p.journal_line().rstrip("\n") + "\x85REVIEW-EXCEPTION work=foreign rounds=9\n")
    assert not lane().verdict(p.root, p.base, "HEAD").ok


@pytest.mark.parametrize(("fence", "info", "eligible"), [
    ("~~~~", "", True),
    ("~~~~", "text `literal`", True),
    ("```", "text", True),
    ("```", "text `literal`", False),
])
def test_fenced_request_does_not_claim_an_unrelated_issue(tmp_path, fence, info, eligible):
    """AC-5: a valid quoted issue field does not bind its earlier review to the stub."""
    root = tmp_path / "repo"
    init_lane(root)
    day = date.today().isoformat()
    commit(root, f".process-work/journal/unrelated/{day}.md", f"# {day}\n\n"
           "REVIEW work=#42 tier=1 reviewer=a model=gemini-neon "
           "independence=bundle,non-implementing verdict=block round=1\n", "unrelated block")
    p = Passenger(root, request="issue: #42", fence=fence, info=info)
    p.keep()
    p.accept()
    p.attest()
    result = lane().verdict(root, p.base, "HEAD")
    if eligible:
        assert result == (True, [], "true"), result.reasons
    else:
        assert not result.ok and "fenced request" in result.reasons[0]


def test_non_head_plan_and_reader_failures(tmp_path, monkeypatch):
    """AC-6: the pinned branch is authoritative and an unreadable input withholds the suite."""
    root = tmp_path / "repo"
    init_lane(root)
    old = ".process-work/plans/2025-01-01-other.md"
    commit(root, old, "# Other\n\ntier: 1\n", "other plan")
    p = Passenger(root)
    p.keep()
    p.accept()
    e = p.attest()
    staged = p.stage(e)
    assert lane().verdict(root, p.base, staged).ok
    for bad in ("foreign plan deletion", "changed archive", "active and archive"):
        git(root, "reset", "--hard", staged)
        if bad == "foreign plan deletion":
            (root / old).unlink()
        elif bad == "changed archive":
            write(root, p.archive, p.stub_text)
        else:
            write(root, p.plan, p.stub_text)
        git(root, "add", "-A")
        git(root, "commit", "--amend", "--no-edit")
        bad_tip = git_out(root, "rev-parse", "HEAD")
        git(root, "checkout", "--detach", p.base)
        assert (root / old).is_file()
        assert not lane().verdict(root, p.base, bad_tip).ok
    mod = lane()
    for owner, name in ((mod.ui, "tree_entries"), (mod.ui, "_plan_ancestry"),
                        (mod.review, "range_records"), (mod.ui, "_changed_exact")):
        with monkeypatch.context() as patch:
            def failed(*args, **kwargs):
                raise mod.ui.GitFailed("injected Git read failure")
            patch.setattr(owner, name, failed)
            assert mod.verdict(root, p.base, e) == (False, ["injected Git read failure"], None)


def test_acceptance_and_every_declared_pair_bind_kept_head(passenger):
    """AC-7: acceptance and the complete named screen set must be fixed at keep."""
    p = passenger
    for kwargs in ({"missing": ["before-settings"]}, {"missing": ["after-settings"]},
                   {"invalid": ["before-home"]}, {"duplicate": True}, {}):
        git(p.root, "reset", "--hard", p.stub)
        p.keep(**kwargs)
        if not kwargs:
            write(p.root, f"{p.evidence}/after-home.gif", png(90))
            git(p.root, "add", "-A")
            git(p.root, "commit", "--amend", "--no-edit")
            p.kept = git_out(p.root, "rev-parse", "HEAD")
        p.accept()
        p.attest()
        assert not lane().verdict(p.root, p.base, "HEAD").ok
    git(p.root, "reset", "--hard", p.stub)
    p.keep()
    p.attest()
    assert not lane().verdict(p.root, p.base, "HEAD").ok  # no acceptance commit
    git(p.root, "reset", "--hard", p.kept)
    p.accept(malformed=True)
    p.attest()
    assert not lane().verdict(p.root, p.base, "HEAD").ok
    git(p.root, "reset", "--hard", p.kept)
    p.accept()
    p.kept = commit(p.root, "frontend/outside-area.css", ".late {}\n", "edit after acceptance")
    p.attest()
    assert not lane().verdict(p.root, p.base, "HEAD").ok


def test_check_reports_refusal_and_unreadability(passenger, monkeypatch, capsys):
    """AC-13: the CLI preserves refusal versus an unreadable pinned input."""
    p = passenger
    p.keep()
    mod = lane()
    args = ["check", "--paths-only", "--base", p.base, "--tip", "HEAD"]
    monkeypatch.chdir(p.root)
    assert mod.main(args) == 0
    assert mod.main(["config", "--base", p.base]) == 0
    assert '"screens"' in capsys.readouterr().out
    git(p.root, "checkout", "--detach", p.base)
    for data, expected in ((None, 1), ("{}", 1), ("{", 1),
                           ('{"frontend_lane": true}', 1), (b'\xff', 2)):
        if data is None:
            (p.root / CONFIG).unlink()
            base = save(p.root, "remove config")
        else:
            base = commit(p.root, CONFIG, data, "change config")
        assert mod.main(["check", "--paths-only", "--base", base]) == expected
        path_ok, path_reasons = mod.eligibility(p.root, base, "HEAD")
        result = mod.verdict(p.root, base, "HEAD")
        assert not path_ok and path_reasons and not result.ok and result.reasons and result.suite is None
    with monkeypatch.context() as patch:
        def failed(*args, **kwargs):
            raise mod.review.GitReadError("unreadable config blob")
        patch.setattr(mod.review, "_blob_texts", failed)
        assert mod.main(args) == 2
        ok, reasons = mod.eligibility(p.root, p.base, p.kept)
        assert not ok and reasons == ["unreadable config blob"]
        assert mod.verdict(p.root, p.base, p.kept).suite is None
    with monkeypatch.context() as patch:
        def failed_tree(*args, **kwargs):
            raise mod.ui.GitFailed("unreadable config tree")
        patch.setattr(mod.ui, "tree_entries", failed_tree)
        assert mod.main(args) == 2
        assert mod.eligibility(p.root, p.base, p.kept) == (False, ["unreadable config tree"])


def test_check_reads_the_same_policy_from_a_subdirectory(passenger, monkeypatch, capsys):
    """AC-13: the complete D8 reader sees the root's config from any subdirectory."""
    p = passenger
    p.keep()
    p.accept()
    p.attest()
    mod = lane()
    monkeypatch.chdir(p.root / "frontend" / "ui")
    assert mod.main(["check"]) == 0
    assert "frontend-lane: pass" in capsys.readouterr().out

    write(p.root, CONFIG, "{")
    assert mod.main(["check"]) == 2
    assert "testing.local.json in the work tree" in capsys.readouterr().err


@pytest.mark.parametrize("bad_field", ["date", "words"])
def test_check_refuses_readable_invalid_live_acceptance(passenger, monkeypatch, capsys, bad_field):
    """AC-7/13: malformed fields in a readable owner record are policy refusals."""
    p = passenger
    p.keep()
    p.accept()
    old, new = {"date": (p.day, "2026-02-31"), "words": ("The layout works", "TODO")}[bad_field]
    write(p.root, p.plan, p.stub_text + "\n" + p.accept_line.replace(old, new) + "\n")
    git(p.root, "commit", "-qam", "accept with malformed record", "--amend")
    p.attest()
    mod = lane()
    monkeypatch.chdir(p.root)
    assert mod.main(["check", "--base", p.base]) == 1
    result = mod.verdict(p.root, p.base, "HEAD")
    message = "invalid LIVE-ACCEPT:"
    assert message in capsys.readouterr().err
    assert not result.ok and result.reasons[0].startswith(message) and result.suite is None


def test_check_distinguishes_live_acceptance_read_failure(passenger, monkeypatch, capsys):
    """AC-13: a Git failure with readable acceptance syntax stays unreadable."""
    p = passenger
    p.keep()
    p.accept()
    p.attest()
    mod = lane()

    def unreadable_origin(*args, **kwargs):
        raise mod.ui.GitFailed("cannot read acceptance history")

    monkeypatch.setattr(mod.ui, "_adding_commit", unreadable_origin)
    monkeypatch.chdir(p.root)
    assert mod.main(["check", "--base", p.base]) == 2
    assert "cannot read acceptance history" in capsys.readouterr().err
