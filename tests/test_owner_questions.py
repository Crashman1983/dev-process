"""Q (questions): a reversible owner decision proceeds on the recommendation, the owner keeps a veto."""
import datetime as dt
import importlib.util
import json
import shlex
import subprocess
import sys
from pathlib import Path

import pytest

from _helpers import commit, git, git_out, write

NOW = dt.datetime(2026, 12, 9, 12, 0, tzinfo=dt.timezone.utc)
PLAN = ".process-work/plans/2026-12-09-feature.md"
BLOCK = """- DECISION NEEDED 2026-12-01 owner: Which list order does the overview use?
  - frame: the overview lists items; the worker stopped at the sort order; plan phase
  - option A: newest first effect: you see fresh items at once
  - option B: by name effect: you find a known item faster
  - recommendation: A fresh items matter most in daily use
  - reversible: yes — the order is one line of code
"""


def _oq(out: Path):
    spec = importlib.util.spec_from_file_location("owner_questions_under_test",
                                                  out / "scripts/process/owner_questions.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


@pytest.fixture
def oq(render_ro):
    return _oq(render_ro({"project_name": "oq"}))


# --- T1: the owner form, the id, one parser -------------------------------------------


def test_form_valid_block_parses(oq):
    block = oq.parse_block(BLOCK)
    assert not isinstance(block, str), block
    assert block.question == "Which list order does the overview use?"
    assert [o.key for o in block.options] == ["A", "B"]
    assert block.options[0].label == "newest first"
    assert block.options[0].effect == "you see fresh items at once"
    assert block.recommendation == "A"
    assert block.reversible is True


@pytest.mark.parametrize("change, reason", [
    (("reversible: yes — the order is one line of code", "reversible: Yes! — fine"), None),
    (("reversible: yes — the order is one line of code", "reversible: yes"), None),
    (("reversible: yes — the order is one line of code", "reversible: yes —"), None),
    (("  - option B: by name effect: you find a known item faster\n", ""), "at least two options"),
    (("  - frame:", "  - frame: once\n  - Frame:"), "duplicate"),
    (("option B: by name", "option A: by name"), "duplicate"),
    (("recommendation: A", "recommendation: C"), "recommendation"),
    (("  - frame: the overview lists items; the worker stopped at the sort order; plan phase\n", ""),
     "frame"),
    (("option A: newest first effect:", "option A: newest first:"), "effect"),
    (("  - reversible: yes — the order is one line of code\n", ""), "reversible"),
    (("  - recommendation: A", "  - wish: A"), "unknown"),
])
def test_form_malformed_classes(oq, change, reason):
    old, new = change
    text = BLOCK.replace(old, new)
    assert text != BLOCK
    block = oq.parse_block(text)
    if reason is None:  # well formed, but not reversible by the grammar
        assert not isinstance(block, str), block
        assert block.reversible is False
    else:
        assert isinstance(block, str) and block.startswith("malformed:"), block
        assert reason in block


@pytest.mark.parametrize("spelling", ["yes — why", "YES – why", "yes -- why", "yes - why", "Yes —   why so"])
def test_form_reversible_grammar(oq, spelling):
    block = oq.parse_block(BLOCK.replace("yes — the order is one line of code", spelling))
    assert block.reversible is True


def test_form_keys_case_insensitive_and_options_numbered(oq):
    text = (BLOCK.replace("frame:", "FRAME:").replace("option A:", "Option 1:")
            .replace("option B:", "option 2:").replace("recommendation: A", "Recommendation: 1"))
    block = oq.parse_block(text)
    assert not isinstance(block, str), block
    assert [o.key for o in block.options] == ["1", "2"] and block.recommendation == "1"


def test_form_question_id(oq):
    a = oq.question_id("7-x", PLAN, "2026-12-09", "Which  list\torder?")
    assert a == oq.question_id("7-x", PLAN, "2026-12-09", "Which list order?")
    assert len(a) == 10 and all(c in "0123456789abcdef" for c in a)
    assert a != oq.question_id("8-x", PLAN, "2026-12-09", "Which list order?")
    assert a != oq.question_id("7-x", PLAN, "2026-12-10", "Which list order?")


def test_q_lines_owner_text(oq):
    q = "Which list order: newest or name?"
    words = 'no: by name, "really"): veto — keep q=abc'
    text = "\n".join([
        "## Decisions",
        f"- DECISION 2026-12-09 proceeded-on-recommendation (veto until 2026-12-10T1200Z, phase plan): "
        f"option A (newest first) — {q} — q=0123456789",
        "  - option A: newest first effect: fresh",
        "  - option B: by name effect: known",
        f'- DECISION 2026-12-09 owner ("{words}"): veto — {q} — q=0123456789',
        "- DECISION NEEDED 2026-12-09 rework: owner veto — redo the plan phase without option A; "
        "the owner's words are in the line above — q=0123456789",
        "```",
        f'- DECISION 2026-12-09 owner ("fenced"): veto — {q} — q=0123456789',
        "```",
    ])
    lines = oq.q_lines(text)
    roles = {ln.role: ln for ln in lines}
    assert sorted(roles) == ["owner", "proceeded", "rework"]
    assert roles["owner"].words == words and roles["owner"].action == "veto"
    assert roles["owner"].question == q
    assert roles["proceeded"].until == "2026-12-10T1200Z" and roles["proceeded"].phase == "plan"
    assert roles["proceeded"].option == "A" and roles["proceeded"].label == "newest first"
    assert roles["rework"].open is True and roles["rework"].phase == "plan"
    late = oq.q_lines(text.replace("q=0123456789\n- DECISION NEEDED", "q=0123456789 (late)\n- DECISION NEEDED"))
    assert next(ln for ln in late if ln.role == "owner").late is True


def test_q_lines_option_and_waiting(oq):
    q = "Ship the export: now?"
    text = "\n".join([
        f"- DECISION NEEDED 2026-12-09 owner (answered 2026-12-09): {q} — q=abcdefabcd",
        "  - option A: now effect: early",
        "  - option B: later effect: safe",
        f'- DECISION 2026-12-09 owner ("B, the dashboard"): option B (later) — {q} — q=abcdefabcd',
        "- DECISION 2026-12-09 owner: a plain owner line — q=zzz",
        "- some prose — q=0123456789",
    ])
    lines = oq.q_lines(text)
    waiting = next(ln for ln in lines if ln.role == "waiting")
    owner = next(ln for ln in lines if ln.role == "owner")
    assert waiting.open is False and waiting.question == q
    assert owner.action == "option" and owner.option == "B" and owner.words == "B, the dashboard"
    assert [ln.role for ln in lines if ln.id == "0123456789"] == ["malformed"]


def test_q_lines_two_of_a_role_are_ambiguous(oq):
    line = ("- DECISION 2026-12-09 proceeded-on-recommendation (veto until 2026-12-10T1200Z, phase plan): "
            "option A (x) — Q? — q=0123456789")
    assert oq.find(oq.q_lines(line + "\n" + line), "0123456789") == "ambiguous"


# --- T2: classification -------------------------------------------------------------


def _block(oq, extra: str = "", reversible: str = "yes — the order is one line of code"):
    return oq.parse_block(BLOCK.replace("yes — the order is one line of code", reversible)
                          .replace("plan phase", "plan phase" + extra))


def test_classify_reversible_without_hits(oq):
    assert oq.classify(_block(oq), [], {}) == ("reversible", [])


@pytest.mark.parametrize("extra, word", [
    (" — the round cap is near", "round cap"), (" — needs a waiver", "waiver"),
    (" — over-wip start", "over-wip"), (" — it changes the goal", "goal"),
    (" — das Ziel", "ziel"), (" — a migration", "migration"), (" — Daten löschen", "lösch"),
    (" — rotate the secret", "secret"), (" — api token", "token"), (" — cost rises", "cost"),
    (" — Kosten", "kosten"), (" — deploy now", "deploy"), (" — in Produktion", "produktion"),
    (" — publish the post", "publish"), (" — veröffentlichen", "veröffentlich"),
    (" — per the reference board", "reference board"), (" — the approved draft", "approved draft"),
])
def test_classify_rules(oq, extra, word):
    cls, reasons = oq.classify(_block(oq, extra), [], {})
    assert cls == "irreversible"
    assert any(word in r for r in reasons), reasons


def test_classify_not_reversible_policy_words_and_paths(oq):
    cls, reasons = oq.classify(_block(oq, reversible="no — the data is gone"), [], {})
    assert cls == "irreversible" and any("reversible" in r for r in reasons)
    cls, reasons = oq.classify(_block(oq, " — the banner"), [], {"owner_veto_words": ["banner"]})
    assert cls == "irreversible" and any("banner" in r for r in reasons)
    # words match at word start only: "goalkeeper" starts with goal, "subgoal" does not
    assert oq.classify(_block(oq, " — a subgoal"), [], {})[0] == "reversible"
    cls, reasons = oq.classify(_block(oq, " — see config/prod.pem"), [], {})
    assert cls == "irreversible" and any("config/prod.pem" in r for r in reasons)
    cls, reasons = oq.classify(_block(oq), ["src/app.py", "daten/löschung.sql"], {})
    assert cls == "irreversible" and any("daten/löschung.sql" in r for r in reasons)
    cls, reasons = oq.classify(_block(oq, " — the goal"), ["db/x.key"], {})
    assert len(reasons) == 2  # every hit reported


@pytest.mark.parametrize("extra, hit", [
    (" — the default host goes into .env", "protected path `.env`"),
    (" — or into .env.local", "protected path `.env.local`"),
    (" — keep the auth-token short", "class word `token`"),
    (" — a db-migration", "class word `migration`"),
])
def test_classify_dotfiles_and_hyphenated_words(oq, extra, hit):
    """Review R1 F8/A8: a named dotfile and a class word after a hyphen are caught."""
    cls, reasons = oq.classify(_block(oq, extra), [], {})
    assert cls == "irreversible" and any(hit in r for r in reasons), reasons


def test_classify_unreadable(oq):
    cls, reasons = oq.classify(_block(oq), None, {})
    assert cls == "irreversible" and any("git" in r for r in reasons)
    assert oq.classify("malformed: x", [], {})[0] == "irreversible"


def test_changed_paths_reads_committed_and_untracked_files(render_git, tmp_path, oq):
    out = render_git(tmp_path / "r", {"project_name": "oq"})
    git(out, "checkout", "-q", "-b", "7-feature")
    commit(out, "daten/löschung.sql", "x\n", "sql")
    write(out, "new dir/deep/x.key", "k\n")
    fork = git_out(out, "rev-parse", "main")
    paths = oq.changed_paths(out, fork)
    assert "daten/löschung.sql" in paths and "new dir/deep/x.key" in paths
    assert oq.classify(_block(oq), paths, {})[0] == "irreversible"
    assert oq.changed_paths(out, "0" * 40) is None


# --- T3: ask (the worker) -----------------------------------------------------------------

PLAN_TEXT = """# Feature

tier: 1
issue: #7

## Decisions

- DECISION 2026-12-09 dev-process: start small.

## Tasks

- [ ] T1 the list
"""


@pytest.fixture
def repo(render_git, tmp_path):
    out = render_git(tmp_path / "r", {"project_name": "oq"})
    git(out, "checkout", "-q", "-b", "7-feature")
    commit(out, PLAN, PLAN_TEXT, "plan")
    return out


def _ask(oq, root, block=BLOCK, *, plan=PLAN, now=NOW):
    return oq.ask(root, plan, block.encode() if isinstance(block, str) else block, now=now)


def _fail_hook(root: Path) -> None:
    hooks = Path(git_out(root, "rev-parse", "--absolute-git-dir")) / "hooks"
    hooks.mkdir(exist_ok=True)
    (hooks / "pre-commit").write_text("#!/bin/sh\nexit 1\n")
    (hooks / "pre-commit").chmod(0o755)


def test_ask_reversible_proceeds_and_commits_only_the_plan(oq, repo, capsys):
    write(repo, "notes.txt", "untracked, stays out\n")
    before = git_out(repo, "rev-parse", "HEAD")
    assert _ask(oq, repo) == 0
    out = capsys.readouterr().out
    assert "proceeded on recommendation A; veto until 2026-12-10T1200Z; continue" in out
    text = (repo / PLAN).read_text()
    qid = oq.question_id("7-feature", PLAN, "2026-12-09", "Which list order does the overview use?")
    assert (f"- DECISION 2026-12-09 proceeded-on-recommendation (veto until 2026-12-10T1200Z, phase unknown): "
            f"option A (newest first) — Which list order does the overview use? — q={qid}") in text
    assert "  - option B: by name effect: you find a known item faster" in text
    assert text.index("proceeded-on-recommendation") < text.index("## Tasks")
    assert not oq._review.open_questions(text)
    assert not any(oq._review.OWNER_DECISION.match(ln) for ln in text.splitlines())
    assert git_out(repo, "log", "-1", "--format=%s") == f"decision: ask q={qid}"
    assert git_out(repo, "diff", "--name-only", f"{before}..HEAD") == PLAN
    assert git_out(repo, "status", "--porcelain") == "?? notes.txt"
    # the same block again is the same record; another block for the id is refused
    assert _ask(oq, repo) == 0 and git_out(repo, "rev-parse", "HEAD~1") == before
    assert _ask(oq, repo, BLOCK.replace("fresh items at once", "new ones")) == 6


def test_ask_irreversible_waits(oq, repo, capsys):
    assert _ask(oq, repo, BLOCK.replace("one line of code", "one line of code; the deploy")) == 3
    out = capsys.readouterr().out
    assert "deploy" in out and "waits for the owner" in out
    text = (repo / PLAN).read_text()
    opened = oq._review.open_questions(text)
    assert len(opened) == 1 and opened[0].group(2) == "owner" and " — q=" in opened[0].group(3)


def test_ask_hours_from_the_policy(oq, repo, capsys):
    pol = repo / "docs/process/model-policy.local.json"
    pol.write_text('{"owner_veto_hours": 2}')
    git(repo, "add", "-A")
    git(repo, "commit", "-qm", "policy")
    assert _ask(oq, repo) == 0
    assert "veto until 2026-12-09T1400Z" in capsys.readouterr().out


def test_ask_policy_from_the_main_checkout_not_the_branch(oq, repo, tmp_path, capsys):
    # review R4 F4: a branch that drops `owner_veto_words` from its policy copy changes nothing
    local = "docs/process/model-policy.local.json"
    git(repo, "checkout", "-q", "main")
    commit(repo, local, '{"owner_veto_words": ["order"]}', "policy: the project's words")
    wt = tmp_path / "wt"
    git(repo, "worktree", "add", "-q", str(wt), "7-feature")
    commit(wt, local, '{"owner_veto_hours": 1}', "policy: the branch drops the words")
    assert _ask(oq, wt) == 3
    assert "policy word `order`" in capsys.readouterr().out


def test_ask_without_a_main_checkout_waits(oq, repo, monkeypatch, capsys):
    # fail closed: no policy to read, no reversible question
    monkeypatch.setattr(oq, "project_root", lambda _root: None)
    assert _ask(oq, repo) == 3
    assert "main checkout cannot be found" in capsys.readouterr().out
    assert len(oq._review.open_questions((repo / PLAN).read_text())) == 1


def test_ask_again_reports_what_the_record_is(oq, repo, capsys):
    # review R4 F1: a question that still waits waits again; a vetoed one is refused
    waiting = BLOCK.replace("one line of code", "the deploy")
    assert _ask(oq, repo, waiting) == 3
    head = git_out(repo, "rev-parse", "HEAD")
    capsys.readouterr()
    assert _ask(oq, repo, waiting) == 3
    assert "still waits for the owner" in capsys.readouterr().out
    assert git_out(repo, "rev-parse", "HEAD") == head
    q2 = "Ship the export now?"
    answered = waiting.replace(QUESTION, q2)
    assert _ask(oq, repo, answered) == 3
    assert _answer(oq, repo, _qid(oq, question=q2), "by name", option="B") == 0
    assert _ask(oq, repo, answered) == 0  # answered with an option: the same record
    q3 = "Which colour does the list use?"
    proceeded = BLOCK.replace(QUESTION, q3)
    assert _ask(oq, repo, proceeded) == 0
    assert _veto(oq, repo, _qid(oq, question=q3), "no, by name") == 0
    head = git_out(repo, "rev-parse", "HEAD")
    capsys.readouterr()
    assert _ask(oq, repo, proceeded) == 2
    assert "vetoed by the owner" in capsys.readouterr().err
    assert git_out(repo, "rev-parse", "HEAD") == head


@pytest.mark.parametrize("case", ["malformed", "not-utf8", "quick", "not-own", "integration", "detached",
                                  "dirty", "no-decisions", "archive", "symlink"])
def test_ask_refusals_write_nothing(oq, repo, case, capsys):
    plan, block = PLAN, BLOCK
    if case == "malformed":
        block = BLOCK.replace("  - option B: by name effect: you find a known item faster\n", "")
    elif case == "not-utf8":
        block = BLOCK.encode() + b"\xff"
    elif case == "quick":
        d = oq._dispatch()
        d._write_record(repo, "7-feature", {"branch": "7-feature", "phase": "execute", "quick": True})
    elif case == "not-own":
        plan = ".process-work/plans/2026-12-09-other.md"
        git(repo, "checkout", "-q", "main")
        commit(repo, plan, PLAN_TEXT.replace("#7", "#9"), "other")
        git(repo, "checkout", "-q", "7-feature")
        git(repo, "merge", "-q", "main", "-m", "m")
    elif case == "integration":
        git(repo, "checkout", "-q", "main")
        git(repo, "merge", "-q", "7-feature")
    elif case == "detached":
        git(repo, "checkout", "-q", "--detach")
    elif case == "dirty":
        (repo / PLAN).write_text(PLAN_TEXT + "\nedit\n")
    elif case == "no-decisions":
        commit(repo, PLAN, PLAN_TEXT.replace("## Decisions", "## Notes"), "no ledger")
    elif case == "archive":
        plan = ".process-work/plans/archive/2026-12-09-feature.md"
        git(repo, "mv", PLAN, plan)
        git(repo, "commit", "-qm", "archive")
    elif case == "symlink":
        plan = ".process-work/plans/2026-12-09-link.md"
        (repo / plan).symlink_to("2026-12-09-feature.md")
        git(repo, "add", "-A")
        git(repo, "commit", "-qm", "link")
    head, status = git_out(repo, "rev-parse", "HEAD"), git_out(repo, "status", "--porcelain")
    assert _ask(oq, repo, block, plan=plan) == 2
    assert capsys.readouterr().err
    assert git_out(repo, "rev-parse", "HEAD") == head and git_out(repo, "status", "--porcelain") == status


def test_ask_hook_failure_restores(oq, repo, capsys):
    before = (repo / PLAN).read_bytes()
    _fail_hook(repo)
    assert _ask(oq, repo) == 5
    assert (repo / PLAN).read_bytes() == before
    assert git_out(repo, "status", "--porcelain") == ""


def test_ask_phase_from_the_dispatch_record(oq, repo, capsys):
    oq._dispatch()._write_record(repo, "7-feature", {"branch": "7-feature", "phase": "plan", "issue": 7})
    assert _ask(oq, repo) == 0
    assert ", phase plan): option A" in (repo / PLAN).read_text()


def test_ask_cli(repo):
    r = subprocess.run([sys.executable, "scripts/process/owner_questions.py", "ask", "--plan", PLAN, "--stdin"],
                       cwd=repo, input=BLOCK, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "proceeded on recommendation A" in r.stdout


def test_cli_from_a_subdirectory_and_an_unreadable_file(repo):
    """Review R1 F9: `veto` from a subdirectory works on the repository; an unreadable
    `--file` is a refusal (exit 2), never a traceback."""
    r = subprocess.run([sys.executable, "scripts/process/owner_questions.py", "ask", "--plan", PLAN, "--file",
                        "no-such-file.md"], cwd=repo, capture_output=True, text=True)
    assert r.returncode == 2 and "Traceback" not in r.stderr, r.stderr
    assert subprocess.run([sys.executable, "scripts/process/owner_questions.py", "ask", "--plan", PLAN, "--stdin"],
                          cwd=repo, input=BLOCK, capture_output=True, text=True).returncode == 0
    qid = git_out(repo, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    r = subprocess.run([sys.executable, "owner_questions.py", "--root", ".", "veto", qid, "--text", "no"],
                       cwd=repo / "scripts/process", capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "rework: owner veto" in (repo / PLAN).read_text()


# --- T4: veto and answer — the owner's words only ---------------------------------------------

LATER = NOW + dt.timedelta(hours=2)
QUESTION = "Which list order does the overview use?"


def _qid(oq, plan=PLAN, date="2026-12-09", question=QUESTION, branch="7-feature"):
    return oq.question_id(branch, plan, date, question)


def _veto(oq, root, qid, text, *, now=LATER, via=None):
    return oq.veto(root, qid, text.encode() if isinstance(text, str) else text, now=now, via=via)


def _answer(oq, root, qid, text, option=None, *, now=LATER):
    return oq.answer(root, qid, text.encode(), option=option, now=now)


def test_veto_w1(oq, repo, capsys):
    assert _ask(oq, repo) == 0
    qid, before = _qid(oq), git_out(repo, "rev-parse", "HEAD")
    words = 'Nein:  by name,\t"please"): veto — q=abc'
    assert _veto(oq, repo, qid, words + "\n") == 0
    text = (repo / PLAN).read_text()
    collapsed = " ".join(words.split())
    assert f'- DECISION 2026-12-09 owner ("{collapsed}"): veto — {QUESTION} — q={qid}' in text
    assert ("- DECISION NEEDED 2026-12-09 rework: owner veto — redo the unknown phase without option A; "
            f"the owner's words are in the line above — q={qid}") in text
    assert git_out(repo, "diff", "--name-only", f"{before}..HEAD") == PLAN
    body = git_out(repo, "log", "-1", "--format=%B")
    assert body.startswith(f"decision: veto q={qid}") and words in body and "answered-via: cli" in body
    lines = oq.find(oq.q_lines(text), qid)
    assert lines["owner"].words == collapsed and lines["rework"].open
    # the controller-facing record: the rework line is an open question, the train holds the branch
    assert any((m.group(2) or "").startswith("rework") for m in oq._review.open_questions(text))
    # same words again: recorded; other words: refused
    assert _veto(oq, repo, qid, words) == 0 and git_out(repo, "rev-parse", "HEAD~1") == before
    assert _veto(oq, repo, qid, "something else") == 6


def test_veto_w1_failed_commit_restores(oq, repo, capsys):
    assert _ask(oq, repo) == 0
    before = (repo / PLAN).read_bytes()
    _fail_hook(repo)
    assert _veto(oq, repo, _qid(oq), "no") == 5
    assert (repo / PLAN).read_bytes() == before
    assert "no" in capsys.readouterr().out


def test_veto_late_reads_late(oq, repo):
    assert _ask(oq, repo) == 0
    assert _veto(oq, repo, _qid(oq), "too late?", now=NOW + dt.timedelta(hours=30)) == 0
    assert f"q={_qid(oq)} (late)" in (repo / PLAN).read_text()


@pytest.mark.parametrize("text, ok", [
    ("", False), ("   \n", False), ("a\x00b", False), ("a\x1bb", False), ("a b", False),
    ("x" * 2001, False), ("the round-cap is mine", False), ("REVIEW-EXCEPTION work=x", False),
    ("tab\tand\r\nnewline: q=0123456789 \"): ok", True), ("ÄÖÜ ß — fine", True),
])
def test_owner_text_rules(oq, text, ok):
    got = oq.owner_text(text.encode())
    if ok:
        assert got[0] is not None and got[0] == " ".join(text.split())
    else:
        assert got[0] is None and got[1]
    assert oq.owner_text(b"\xff")[0] is None


def test_veto_idempotent_and_locations(oq, repo, capsys):
    assert _veto(oq, repo, "0123456789", "no") == 2  # not found
    assert _veto(oq, repo, "XYZ", "no") == 2  # not an id
    assert _ask(oq, repo) == 0
    qid = _qid(oq)
    # another host's branch: only on a remote-tracking ref, no worktree here carries it
    git(repo, "update-ref", "refs/remotes/origin/7-feature", "HEAD")
    git(repo, "reset", "-q", "--hard", "HEAD~1")
    assert _veto(oq, repo, qid, "no") == 3
    assert "origin/7-feature" in capsys.readouterr().err


def test_veto_on_a_waiting_question_is_refused(oq, repo):
    assert _ask(oq, repo, BLOCK.replace("one line of code", "the deploy")) == 3
    assert _veto(oq, repo, _qid(oq), "no") == 2


def test_answer_confirms_or_answers(oq, repo, capsys):
    assert _ask(oq, repo) == 0
    qid = _qid(oq)
    assert _answer(oq, repo, qid, "ok", option="B") == 2  # another option on a proceeded id: veto
    assert _answer(oq, repo, qid, "fine, keep A") == 0
    text = (repo / PLAN).read_text()
    assert f'- DECISION 2026-12-09 owner ("fine, keep A"): option A (newest first) — {QUESTION} — q={qid}' in text
    assert "rework" not in text
    # a waiting question: --option must name a block option; the question is marked answered
    q2 = "Ship the export now?"
    block2 = BLOCK.replace(QUESTION, q2).replace("one line of code", "the deploy")
    assert _ask(oq, repo, block2) == 3
    q2id = _qid(oq, question=q2)
    assert _answer(oq, repo, q2id, "yes") == 2
    assert _answer(oq, repo, q2id, "yes", option="C") == 2
    assert _answer(oq, repo, q2id, "by name please", option="B") == 0
    text = (repo / PLAN).read_text()
    assert f"- DECISION NEEDED 2026-12-09 owner (answered 2026-12-09): {q2} — q={q2id}" in text
    assert f'owner ("by name please"): option B (by name) — {q2} — q={q2id}' in text
    assert not oq._review.open_questions(text)


def test_veto_into_an_unclosed_fence_writes_nothing(oq, repo, capsys):
    """Review R1 A7: a line written inside a fence left open would read as a quotation —
    the veto (and `ask`) refuse, nothing written."""
    assert _ask(oq, repo) == 0
    qid = _qid(oq)
    text = (repo / PLAN).read_text().replace("\n## Tasks", "\n```text\nx = 1\n\n## Tasks")
    head = commit(repo, PLAN, text, "a snippet, its fence left open")
    assert _veto(oq, repo, qid, "no") == 2
    assert git_out(repo, "rev-parse", "HEAD") == head and (repo / PLAN).read_text() == text
    assert _ask(oq, repo, BLOCK.replace("Which list order", "Which colour")) == 2
    assert git_out(repo, "rev-parse", "HEAD") == head


def test_veto_reads_the_plan_after_the_wait(oq, repo, monkeypatch):
    """Review R1 F6: a worker's commit during the wait for a clean plan is read — the line
    numbers and the owner lines come from the plan as it is then."""
    assert _ask(oq, repo, BLOCK.replace("one line of code", "the deploy")) == 3
    qid = _qid(oq)

    def worker_commits(wt, rel):
        text = (wt / rel).read_text().replace("## Decisions\n", "## Decisions\n\n- DECISION 2026-12-09 dev-process: more.\n")
        commit(wt, rel, text, "worker")
        return True

    monkeypatch.setattr(oq, "_wait_clean", worker_commits)
    assert _answer(oq, repo, qid, "by name", option="B") == 0
    roles = oq.find(oq.q_lines((repo / PLAN).read_text()), qid)
    assert not roles["waiting"].open and roles["owner"].option == "B"


@pytest.mark.parametrize("action", ["veto", "answer"])
def test_veto_on_a_dirty_plan_says_it_was_not_recorded(oq, repo, monkeypatch, capsys, action):
    """Audit problem 4: a plan the worker is still editing keeps the owner's words out — the
    owner reads that the veto was NOT recorded, a non-zero exit, and the command to retry."""
    assert _ask(oq, repo) == 0
    qid, head = _qid(oq), git_out(repo, "rev-parse", "HEAD")
    write(repo, PLAN, (repo / PLAN).read_text() + "\nworker edits in flight\n")
    monkeypatch.setattr(oq, "DIRTY_WAIT", 0.0)
    capsys.readouterr()
    rc = (_veto(oq, repo, qid, "by name", via="bridge") if action == "veto"
          else oq.answer(repo, qid, b"fine", now=LATER, via="bridge"))
    assert rc == oq.EXIT_DIRTY != 0
    err = capsys.readouterr().err
    assert f"the {action} of q={qid} was NOT recorded" in err
    assert f"owner_questions.py {action} {qid}" in err and "retry" in err
    assert "--via bridge" in err  # review F4: the retry keeps the route mark
    assert git_out(repo, "rev-parse", "HEAD") == head
    assert "owner (" not in (repo / PLAN).read_text()


def test_veto_ignores_a_stray_copy_of_a_plan(oq, repo):
    """Review R1 F6/A6 (L-Q4): W1 finds the id in the branch's own plans at HEAD — an
    untracked copy of the plan in the worktree is neither a second hit nor a target."""
    assert _ask(oq, repo) == 0
    write(repo, ".process-work/plans/2026-12-09-feature-copy.md", (repo / PLAN).read_text())
    assert _veto(oq, repo, _qid(oq), "no") == 0
    assert "rework: owner veto" in (repo / PLAN).read_text()
    assert "rework: owner veto" not in (repo / ".process-work/plans/2026-12-09-feature-copy.md").read_text()


def test_veto_on_a_stacked_branch(oq, repo, tmp_path, capsys):
    """Review R1 A6: a branch stacked on the asking branch carries the same plan in its own
    range — the veto finds the id twice and refuses (exit 2, nothing written)."""
    assert _ask(oq, repo) == 0
    qid = _qid(oq)
    child = tmp_path / "wt-8-child"
    git(repo, "worktree", "add", "-q", "-b", "8-child", str(child), "7-feature")
    head = git_out(repo, "rev-parse", "HEAD")
    assert _veto(oq, repo, qid, "no") == 2
    assert "ambiguous" in capsys.readouterr().err and git_out(repo, "rev-parse", "HEAD") == head


def test_prefilter_marks_are_in_the_parsers_patterns(oq):
    """Review R1 deviation 3: the prefilters stay exhaustive — each fixed string is part of
    the pattern every parsed line must match, matched case-sensitively."""
    import re
    assert oq.Q_MARK in oq._TAIL.pattern and not oq._TAIL.flags & re.IGNORECASE
    assert oq.NEED_MARK in oq._review.DECISION_NEEDED.pattern
    assert not oq._review.DECISION_NEEDED.flags & re.IGNORECASE


def _merge(repo: Path) -> None:
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", "7-feature", "-m", "merge feature")


def test_veto_after_merge(oq, repo, capsys):
    assert _ask(oq, repo) == 0
    qid = _qid(oq)
    _merge(repo)
    assert _answer(oq, repo, qid, "keep") == 2  # merged: only a veto
    assert "already merged" in capsys.readouterr().err
    assert _veto(oq, repo, qid, "Nein, nach Name") == 0
    branch = f"owner-veto/{qid}"
    assert git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/{branch}", check=False).returncode == 0
    assert git(repo, "rev-parse", "--verify", "--quiet", f"refs/remotes/origin/{branch}",
               check=False).returncode != 0  # never pushed
    rel = f".process-work/plans/2026-12-09-owner-veto-{qid}.md"
    shown = git_out(repo, "show", f"{branch}:{rel}")
    assert "tier: 1" in shown and "## Decisions" in shown
    assert f'- DECISION 2026-12-09 owner ("Nein, nach Name"): veto — {QUESTION} — q={qid}' in shown
    assert "steward: follow-up for owner veto" in shown and shown.rstrip().endswith(f"q={qid}")
    assert git_out(repo, "rev-parse", f"{branch}~1") == git_out(repo, "rev-parse", "main")
    # rerun: the same words are recorded, other words refused
    assert _veto(oq, repo, qid, "Nein, nach Name") == 0
    assert _veto(oq, repo, qid, "anders") == 6


def test_veto_after_merge_failure_removes_what_it_made(oq, repo, capsys):
    assert _ask(oq, repo) == 0
    qid = _qid(oq)
    _merge(repo)
    _fail_hook(repo)
    assert _veto(oq, repo, qid, "Nein") == 7
    assert 'owner ("Nein"): veto' in capsys.readouterr().out
    assert git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/owner-veto/{qid}",
               check=False).returncode != 0
    assert not any("owner-veto" in ln for ln in git_out(repo, "worktree", "list").splitlines())


def test_raced_veto_rerun(oq, repo, capsys):
    assert _ask(oq, repo) == 0
    qid, asked = _qid(oq), git_out(repo, "rev-parse", "HEAD")
    assert _veto(oq, repo, qid, "Nein") == 0  # local W1 veto, then the branch departs without it
    git(repo, "checkout", "-q", "main")
    git(repo, "merge", "-q", "--no-ff", asked, "-m", "train merge")
    assert _veto(oq, repo, qid, "Nein") == 0  # the rerun takes W2
    assert git(repo, "rev-parse", "--verify", "--quiet", f"refs/heads/owner-veto/{qid}",
               check=False).returncode == 0


@pytest.mark.parametrize("trail", ["  ", " \t", "\u00a0"])
def test_a_q_line_with_trailing_whitespace_stays_a_q_line(oq, repo, trail):
    """Review R2 attack 1: trailing whitespace (a Markdown hard break, an editor's space) on a
    proceeded line keeps it vetoable — the parser reads it as `DECISION_NEEDED` does."""
    assert _ask(oq, repo) == 0
    qid = _qid(oq)
    text = (repo / PLAN).read_text().replace(f"— q={qid}\n", f"— q={qid}{trail}\n")
    commit(repo, PLAN, text, "a trailing space")
    assert oq.find(oq.q_lines(text), qid)["proceeded"].option == "A"
    assert [r["state"] for r in oq.vetoable(repo, LATER) if r["id"] == qid] == ["open"]
    assert _veto(oq, repo, qid, "no") == 0
    text = (repo / PLAN).read_text().replace(f"the line above — q={qid}\n", f"the line above — q={qid}{trail}\n")
    roles = oq.find(oq.q_lines(text), qid)
    assert roles["rework"].open and roles["owner"].action == "veto"


def _merge_followup(repo: Path, qid: str) -> None:
    """The steward finishes the follow-up: archives its plan, merges it, drops the branch."""
    branch = f"owner-veto/{qid}"
    wt = Path([ln.split()[0] for ln in git_out(repo, "worktree", "list").splitlines() if f"[{branch}]" in ln][0])
    rel = f".process-work/plans/2026-12-09-owner-veto-{qid}.md"
    (wt / ".process-work/plans/archive").mkdir(parents=True, exist_ok=True)
    git(wt, "mv", rel, rel.replace("plans/", "plans/archive/"))
    git(wt, "commit", "-qm", "archive the follow-up")
    git(repo, "merge", "-q", "--no-ff", branch, "-m", "merge follow-up")
    git(repo, "worktree", "remove", "--force", str(wt))
    git(repo, "branch", "-D", branch)


def test_veto_after_a_merged_follow_up_stays_vetoed(oq, repo, capsys):
    """Review R2 attack 2: once `owner-veto/<id>` merged and is gone, the id stays vetoed —
    a second veto is refused (other words) or already recorded (same words), nothing new is
    made, and the tower shows it vetoed without a follow-up finding."""
    assert _ask(oq, repo) == 0
    qid = _qid(oq)
    _merge(repo)
    assert _veto(oq, repo, qid, "Nein, nach Name") == 0
    _merge_followup(repo, qid)
    head, refs = git_out(repo, "rev-parse", "HEAD"), git_out(repo, "for-each-ref", "refs/heads")
    for now in (LATER, NOW + dt.timedelta(days=3)):
        [row] = [r for r in oq.vetoable(repo, now) if r["id"] == qid]
        assert row["state"] == "vetoed" and row["flags"] == []
    assert _veto(oq, repo, qid, "ganz andere Worte") == 6
    assert _veto(oq, repo, qid, "Nein, nach Name") == 0
    assert git_out(repo, "rev-parse", "HEAD") == head and git_out(repo, "for-each-ref", "refs/heads") == refs


def test_answer_on_a_proceeded_id_without_its_items_keeps_the_label(oq, repo):
    """Review R2 F6: the block's items removed, the confirmation still names the label."""
    assert _ask(oq, repo) == 0
    qid = _qid(oq)
    text = "".join(ln for ln in (repo / PLAN).read_text().splitlines(keepends=True)
                   if not ln.startswith("  - "))
    commit(repo, PLAN, text, "items gone")
    assert _answer(oq, repo, qid, "fine") == 0
    assert f'owner ("fine"): option A (newest first) — {QUESTION} — q={qid}' in (repo / PLAN).read_text()


def test_veto_cli(repo):
    py = [sys.executable, "scripts/process/owner_questions.py"]
    assert subprocess.run([*py, "ask", "--plan", PLAN, "--stdin"], cwd=repo, input=BLOCK,
                          capture_output=True, text=True).returncode == 0
    qid = git_out(repo, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    r = subprocess.run([*py, "veto", qid, "--text", "nein", "--via", "session"], cwd=repo,
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "answered-via: session" in git_out(repo, "log", "-1", "--format=%B")


CONFIRM_WORK = Path(PLAN).stem
CONFIRM_RECORD = f"docs/process/confirmations/{CONFIRM_WORK}.json"
OWNER_EXAMPLES = "\n## Owner examples\n\n- EX-1: two files → both appear\n- EX-2: no files → empty list\n"


def _confirm_cli(repo, *args, work=CONFIRM_WORK):
    script = repo / "scripts/process/owner_questions.py"
    return subprocess.run([sys.executable, str(script), "confirm", work, "--examples", *args],
                          cwd=repo, capture_output=True, text=True)


def _confirmation_preview(repo, *args, work=CONFIRM_WORK):
    result = _confirm_cli(repo, *args, work=work)
    assert result.returncode == 0, result.stderr
    digest, = [line.split(":", 1)[1].strip() for line in result.stdout.splitlines()
               if line.startswith("digest:")]
    return digest, result.stdout


def _risky_plan(repo, risk="critical"):
    return commit(repo, PLAN, PLAN_TEXT.replace("tier: 1", f"tier: 1\nrisk: {risk}")
                  + OWNER_EXAMPLES, "define owner examples")


@pytest.mark.parametrize("archived", [False, True])
def test_confirm_writes_sidecar_only(repo, archived):
    _risky_plan(repo)
    if archived:
        rel = PLAN.replace("plans/", "plans/archive/")
        (repo / rel).parent.mkdir(exist_ok=True)
        git(repo, "mv", PLAN, rel)
        git(repo, "commit", "-qm", "archive plan")
        git(repo, "checkout", "-q", "main")
        linked = repo.parent / "linked checkout"
        git(repo, "worktree", "add", "-q", str(linked), "7-feature")
        repo = linked
    else:
        rel = PLAN
    before = git_out(repo, "rev-parse", "HEAD")
    plan_before = (repo / rel).read_bytes()
    write(repo, "staged.txt", "worker staging\n")
    git(repo, "add", "--", "staged.txt")
    write(repo, "staged.txt", "worker worktree edits\n")
    status = git_out(repo, "status", "--porcelain")
    staged = git_out(repo, "ls-files", "--stage", "staged.txt")

    digest, preview = _confirmation_preview(repo)
    assert "risk: critical" in preview and "EX-1: two files → both appear" in preview
    assert "EX-2: no files → empty list" in preview and len(digest) == 64
    assert git_out(repo, "rev-parse", "HEAD") == before
    assert not (repo / CONFIRM_RECORD).exists()

    result = _confirm_cli(repo, "--digest", digest, "--via", "bridge")
    assert result.returncode == 0, result.stderr
    assert git_out(repo, "rev-parse", "HEAD^") == before
    assert git_out(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD") == CONFIRM_RECORD
    assert (repo / rel).read_bytes() == plan_before
    assert git_out(repo, "status", "--porcelain") == status
    assert git_out(repo, "ls-files", "--stage", "staged.txt") == staged
    record = json.loads((repo / CONFIRM_RECORD).read_bytes())
    assert {key: record[key] for key in ("work", "issue", "risk", "digest", "via")} == {
        "work": CONFIRM_WORK, "issue": 7, "risk": "critical", "digest": digest, "via": "bridge",
    }
    assert dt.datetime.fromisoformat(record["confirmed_at"]).utcoffset() == dt.timedelta(0)


@pytest.mark.parametrize("race", [False, True])
def test_reconfirm_failure_restores_previous_record(repo, race):
    _risky_plan(repo)
    digest, _ = _confirmation_preview(repo)
    assert _confirm_cli(repo, "--digest", digest).returncode == 0
    path = repo / CONFIRM_RECORD
    previous = path.read_bytes()
    tip = git_out(repo, "rev-parse", "HEAD")
    write(repo, "staged.txt", "worker staging\n")
    git(repo, "add", "--", "staged.txt")
    status = git_out(repo, "status", "--porcelain")

    if race:
        git_dir = Path(git_out(repo, "rev-parse", "--absolute-git-dir"))
        worker_tip = git_out(repo, "commit-tree", "HEAD^{tree}", "-p", tip, "-m", "worker commit")
        hook = git_dir / "hooks/pre-commit"
        hook.write_text(f"#!/bin/sh\ngit update-ref HEAD {worker_tip} {tip}\n")
        hook.chmod(0o755)
        expected_tip, expected_exit = worker_tip, 4
    else:
        _fail_hook(repo)
        expected_tip, expected_exit = tip, 5

    result = _confirm_cli(repo, "--digest", digest, "--via", "bridge")
    assert (result.returncode, git_out(repo, "rev-parse", "HEAD")) == (expected_exit, expected_tip), result.stderr
    assert path.read_bytes() == previous
    assert git_out(repo, "status", "--porcelain") == status


def test_confirm_preserves_new_tip_in_ref_update_race(oq, repo, monkeypatch):
    _risky_plan(repo)
    digest, _ = _confirmation_preview(repo)
    assert _confirm_cli(repo, "--digest", digest).returncode == 0
    original = git_out(repo, "rev-parse", "HEAD")
    worker = git_out(repo, "commit-tree", "HEAD^{tree}", "-p", original, "-m", "worker advances branch")
    record = (repo / CONFIRM_RECORD).read_bytes()
    write(repo, "staged.txt", "worker staging\n")
    git(repo, "add", "--", "staged.txt")
    index = (repo / git_out(repo, "rev-parse", "--git-path", "index"))
    previous_index = index.read_bytes()
    run_git = oq._git

    def competing_update(root, *args, **kwargs):
        if args[0] == "update-ref" and args[-1] == original:
            git(root, "update-ref", "refs/heads/7-feature", worker, original)
        return run_git(root, *args, **kwargs)

    monkeypatch.setattr(oq, "_git", competing_update)
    assert oq.confirm(repo, CONFIRM_WORK, digest=digest, via="bridge") == 4
    assert git_out(repo, "rev-parse", "HEAD") == worker
    assert (repo / CONFIRM_RECORD).read_bytes() == record and index.read_bytes() == previous_index


def test_confirm_refuses_commit_hook_staging_another_path(repo):
    original = _risky_plan(repo)
    digest, _ = _confirmation_preview(repo)
    write(repo, "staged.txt", "worker staging\n")
    git(repo, "add", "--", "staged.txt")
    index = (repo / git_out(repo, "rev-parse", "--git-path", "index"))
    previous_index = index.read_bytes()
    hooks = Path(git_out(repo, "rev-parse", "--absolute-git-dir")) / "hooks"
    hook = hooks / "pre-commit"
    hook.write_text("#!/bin/sh\ngit add -- staged.txt\n")
    hook.chmod(0o755)

    result = _confirm_cli(repo, "--digest", digest)
    assert result.returncode == 5, result.stderr
    assert git_out(repo, "rev-parse", "HEAD") == original
    assert not (repo / CONFIRM_RECORD).exists() and index.read_bytes() == previous_index


def test_confirm_preserves_prepared_index_after_index_install_error(oq, repo, monkeypatch, capsys):
    original = _risky_plan(repo)
    digest, _ = _confirmation_preview(repo)
    write(repo, "staged.txt", "worker staging\n")
    git(repo, "add", "--", "staged.txt")
    index = (repo / git_out(repo, "rev-parse", "--git-path", "index"))
    lock = index.with_name("index.lock")
    previous_index = index.read_bytes()
    staged = git_out(repo, "ls-files", "--stage", "staged.txt")
    replace = oq.os.replace

    def failed_index_install(source, target):
        if (source, target) == (lock, index):
            raise OSError("index install failed")
        return replace(source, target)

    monkeypatch.setattr(oq.os, "replace", failed_index_install)
    assert oq.confirm(repo, CONFIRM_WORK, digest=digest) == 5
    head = git_out(repo, "rev-parse", "HEAD")
    assert git_out(repo, "rev-parse", "HEAD^") == original
    assert git_out(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", "HEAD") == CONFIRM_RECORD
    assert index.read_bytes() == previous_index and lock.exists()
    prepared = oq._git(repo, "ls-files", "--stage", "--", "staged.txt", index=lock)
    assert prepared.returncode == 0 and prepared.stdout.decode().strip() == staged
    output = capsys.readouterr().err
    assert head in output and str(lock) in output


def test_confirm_override_is_explicit(repo):
    _risky_plan(repo, "low")
    digest, preview = _confirmation_preview(repo, "--risk", "low")
    assert "risk: low" in preview
    result = _confirm_cli(repo, "--digest", digest, "--risk", "low")
    assert result.returncode == 0, result.stderr
    saved = json.loads((repo / CONFIRM_RECORD).read_text())
    assert saved["risk"] == "low" and saved["risk_override"] is True


@pytest.mark.parametrize("risk", ["low", "critical"])
def test_confirm_override_requires_the_plan_to_declare_it(repo, risk):
    tip = _risky_plan(repo, "elevated")
    digest, _ = _confirmation_preview(repo)
    result = _confirm_cli(repo, "--digest", digest, "--risk", risk)
    assert result.returncode == 2, result.stderr
    assert "plan" in result.stderr and "risk" in result.stderr
    assert not (repo / CONFIRM_RECORD).exists() and git_out(repo, "rev-parse", "HEAD") == tip


def test_confirm_preview_uses_committed_plan_and_write_waits_for_clean(oq, repo, monkeypatch):
    tip = _risky_plan(repo)
    digest, _ = _confirmation_preview(repo)
    write(repo, PLAN, (repo / PLAN).read_text().replace("both appear", "the newest appears"))
    current, preview = _confirmation_preview(repo)
    assert current == digest and "both appear" in preview
    monkeypatch.setattr(oq, "DIRTY_WAIT", 0.0)
    assert oq.confirm(repo, CONFIRM_WORK, digest=digest) == 4
    assert not (repo / CONFIRM_RECORD).exists() and git_out(repo, "rev-parse", "HEAD") == tip


def test_confirm_failed_first_commit_leaves_index_and_worktree_intact(repo):
    tip = _risky_plan(repo)
    digest, _ = _confirmation_preview(repo)
    write(repo, "staged.txt", "worker staging\n")
    git(repo, "add", "--", "staged.txt")
    index = (repo / git_out(repo, "rev-parse", "--git-path", "index"))
    before = index.read_bytes()
    _fail_hook(repo)
    result = _confirm_cli(repo, "--digest", digest)
    assert result.returncode == 5, result.stderr
    assert git_out(repo, "rev-parse", "HEAD") == tip and index.read_bytes() == before
    assert not (repo / CONFIRM_RECORD).exists()


def test_changed_example_unconfirms(oq, repo):
    _risky_plan(repo)
    digest, _ = _confirmation_preview(repo)
    assert _confirm_cli(repo, "--digest", digest).returncode == 0
    path = repo / CONFIRM_RECORD
    saved = path.read_bytes()
    tip = commit(repo, PLAN, (repo / PLAN).read_text().replace("both appear", "the newest appears"),
                 "change owner example")
    result = _confirm_cli(repo, "--digest", digest)
    assert result.returncode == 2 and "digest" in result.stderr
    assert path.read_bytes() == saved and git_out(repo, "rev-parse", "HEAD") == tip
    assert oq._hold.status(repo, tip, "main") == [oq._hold.Hold(CONFIRM_WORK, 7, "digest-changed")]


def test_copied_confirmation_rejected(oq, repo):
    _risky_plan(repo)
    digest, _ = _confirmation_preview(repo)
    assert _confirm_cli(repo, "--digest", digest).returncode == 0
    copied_work = "2026-12-09-other-feature"
    commit(repo, f".process-work/plans/{copied_work}.md", (repo / PLAN).read_bytes(), "copy examples")
    result = _confirm_cli(repo, "--digest", digest, work=copied_work)
    assert result.returncode == 2 and "digest" in result.stderr
    copied_record = f"docs/process/confirmations/{copied_work}.json"
    assert not (repo / copied_record).exists()
    tip = commit(repo, copied_record, (repo / CONFIRM_RECORD).read_bytes(), "copy confirmation")
    assert oq._hold.Hold(copied_work, 7, "unconfirmed") in oq._hold.status(repo, tip, "main")


@pytest.mark.parametrize("event", ["option", "confirm", "veto", "other-open"])
def test_answer_resume_requires_waiting_to_answered_transition(oq, repo, monkeypatch, event):
    now = dt.datetime.now(dt.timezone.utc)
    start = git_out(repo, "rev-parse", "HEAD")
    was_waiting = event in ("option", "other-open")
    block = BLOCK.replace("reversible: yes", "reversible: no") if was_waiting else BLOCK
    assert _ask(oq, repo, block, now=now) == (3 if was_waiting else 0)
    qid = git_out(repo, "log", "-1", "--format=%s").rsplit("=", 1)[1]
    if event == "other-open":
        assert _ask(oq, repo, block.replace(QUESTION, "Which export is in scope?"), now=now) == 3

    d = oq._dispatch()
    monkeypatch.setenv("PROCESS_PHASE", "plan")
    # Give even the negative cases the pins of an otherwise eligible report.
    report = d._report.write_report(repo, "blocked", issue=7, note="Choice", worker="7-feature",
                                    blocked_class="decision", question=qid)
    rec = {"branch": "7-feature", "phase": "plan", "issue": 7, "worktree": str(repo),
           "started": report["epoch"] - 60, "start_head": start}
    if event == "veto":
        assert _veto(oq, repo, qid, "Prefer names", now=now) == 0
    else:
        selected = "B" if was_waiting else "A"
        assert _answer(oq, repo, qid, "Use this option", option=selected, now=now) == 0

    state = oq.answer_state(repo, rec, report, d)
    if event == "option":
        assert isinstance(state, oq.AnswerState) and state.option == "B" and state.id == qid
    else:
        assert state is False


def _missing_pin_cli(repo, work, head, *args):
    script = repo / "scripts/process/owner_questions.py"
    return subprocess.run([sys.executable, str(script), "confirm", "--missing-pin", head,
                           "--work", work, *args], cwd=repo, capture_output=True, text=True)


def _missing_pin_digest(repo, work, head):
    result = _missing_pin_cli(repo, work, head)
    assert result.returncode == 0, result.stdout + result.stderr
    return result.stdout.split("digest: ")[1].strip()


def test_missing_pin_confirm_per_head(oq, repo):
    """AC-4, H2#4: a receipt is bound to the exact work alias and head."""
    import hashlib

    git(repo, "checkout", "-qb", "feature")
    work, other = "owner/repo#7", "owner/repo#8"
    first, second = "1" * 40, "2" * 40
    base = git_out(repo, "rev-parse", "main")
    journal = ".process-work/journal/pins.md"

    def pin(work, head, round_number):
        return (f"REVIEW work={work}-plan tier=2 reviewer=fresh model=cross "
                f"independence=bundle,non-implementing verdict=pass round={round_number} base={base} head={head}\n")

    commit(repo, journal, pin(work, first, 1) + pin(work, second, 2) + pin(other, second, 1), "record the pins")
    for alias, head in [(work, first), (other, second), (work, second)]:
        digest = _missing_pin_digest(repo, alias, head)
        assert digest == hashlib.sha256(f"pin\0{alias}\0{head}".encode()).hexdigest()
        result = _missing_pin_cli(repo, alias, head, "--digest", digest)
        assert result.returncode == 0, result.stdout + result.stderr
        tip = git_out(repo, "rev-parse", "HEAD")
        path_hash = hashlib.sha256(f"{alias}\0{head}".encode()).hexdigest()[:16]
        rel = f"docs/process/confirmations/missing-{path_hash}.json"
        assert git_out(repo, "diff-tree", "--no-commit-id", "--name-only", "-r", tip) == rel
        result = _missing_pin_cli(repo, alias, head, "--digest", digest)
        assert result.returncode == 0, result.stdout + result.stderr
        assert git_out(repo, "rev-parse", "HEAD") == tip
        holds = {row.work for row in oq._hold.status(repo, "HEAD", "main")}
        assert (work in holds) == ((alias, head) != (work, second))

    # Removing a pin from the committed range (squash) invalidates an old preview.
    git(repo, "reset", "--hard", "main")
    result = _missing_pin_cli(repo, work, second, "--digest", digest)
    assert result.returncode != 0
    assert "no longer missing" in result.stderr
    assert git_out(repo, "rev-parse", "HEAD") == base


def test_missing_pin_confirmation_rejects_malformed_candidate(repo):
    """H2#3: the CAS candidate must still contain the exact validated receipt after hooks."""
    git(repo, "checkout", "-qb", "feature")
    work, head = "pathless", "3" * 40
    base = git_out(repo, "rev-parse", "main")
    tip = commit(repo, ".process-work/journal/pins.md",
                 f"REVIEW work={work}-plan tier=2 reviewer=fresh model=cross "
                 f"independence=bundle,non-implementing verdict=pass round=1 base={base} head={head}\n",
                 "record the pin")
    digest = _missing_pin_digest(repo, work, head)
    hook = repo / ".git/hooks/pre-commit"
    hook.write_text("#!/bin/sh\nfor path in docs/process/confirmations/missing-*.json; do\n"
                    "  printf '{}\\n' > \"$path\"\n  git add -- \"$path\"\ndone\n")
    hook.chmod(0o755)
    result = _missing_pin_cli(repo, work, head, "--digest", digest)
    assert result.returncode != 0
    assert "candidate confirmation contents changed" in result.stderr
    assert git_out(repo, "rev-parse", "HEAD") == tip
    assert git_out(repo, "status", "--porcelain") == ""


# --- U3.3: the digest — the open owner questions as one message, nothing answered ---------


def test_digest_renders_open_questions_as_one_message_and_answers_nothing(oq, repo, capsys):
    assert _ask(oq, repo) == 0  # proceeds on A, veto window open
    waits = BLOCK.replace("Which list order does the overview use?", "Ship the export now?").replace(
        "one line of code", "one line of code; the deploy")
    assert _ask(oq, repo, waits) == 3
    d = oq._dispatch()
    d.deliver_hold(repo, "umbrella:2026-07-04-package/a", "dropped-predecessor", {
        "umbrella": "2026-07-04-package", "question": "a was dropped — what happens to b?",
        "options": [{"label": "A", "text": "roll b too"}, {"label": "B", "text": "drop the dependency"}],
        "recommendation": "A"}, stamp=["a", ["b"]], source="umbrella-order")
    holds = d.common_dir(repo) / d.DISPATCH_DIR / "queue" / "holds.jsonl"
    before = (git_out(repo, "rev-parse", "HEAD"), git_out(repo, "status", "--porcelain"),
              (repo / PLAN).read_bytes(), holds.read_bytes())
    capsys.readouterr()
    result = oq.digest(repo, now=NOW)
    kinds = {i["kind"]: i for i in result["items"]}
    assert set(kinds) == {"veto-window", "waiting", "hold"}, result
    assert kinds["veto-window"]["veto_until"] == "2026-12-10T1200Z"
    assert kinds["veto-window"]["recommendation"].startswith("A")
    assert kinds["waiting"]["question"] == "Ship the export now?" and kinds["waiting"]["recommendation"].startswith("A")
    assert kinds["hold"]["recommendation"] == "A"
    text = oq.render_digest(result)
    assert text.startswith("owner questions — all open (3), one message")
    assert "veto until 2026-12-10T1200Z" in text and "waits for the owner" in text
    assert text.count("recommendation: A") == 3
    assert oq.main(["--root", str(repo), "digest"]) == 0
    assert "Ship the export now?" in capsys.readouterr().out
    after = (git_out(repo, "rev-parse", "HEAD"), git_out(repo, "status", "--porcelain"),
             (repo / PLAN).read_bytes(), holds.read_bytes())
    assert after == before  # nothing answered, nothing written
    [command] = kinds["waiting"]["commands"]
    assert " --option A " in command
    args = shlex.split(command.replace("<the owner's words>", "yes, ship it"))
    assert oq.main(["--root", str(repo), *args]) == 0, capsys.readouterr()  # the rendered command answers
    unknown = oq.digest(repo, umbrella="2026-07-04-none")
    assert unknown["items"] == [] and "no readable umbrella" in unknown["problem"]


def test_digest_says_unknown_when_the_integration_plans_cannot_be_read(oq, repo, monkeypatch, capsys):
    """An unreadable integration snapshot may hide a merged question whose veto window is still
    open: both formats say `unknown — <why>`, never `none open`."""
    real = oq._review.record_texts
    monkeypatch.setattr(oq._review, "record_texts",
                        lambda root, kinds, ref=None, **kw: None if ref else real(root, kinds, ref=ref, **kw))
    capsys.readouterr()
    assert oq.main(["--root", str(repo), "digest"]) == 0
    text = capsys.readouterr().out
    assert "none open" not in text and "unknown — the plans on" in text, text
    assert oq.main(["--root", str(repo), "digest", "--json"]) == 0
    got = json.loads(capsys.readouterr().out)
    assert got["items"] == [] and got["unknown"] and got["unknown"][0].startswith("unknown — the plans on"), got


def test_digest_scoped_to_an_umbrella_keeps_a_landed_parts_late_veto(oq, repo, monkeypatch):
    """A part landed with its question's veto window still open: the merged row names the
    integration ref, not the part's branch — the scoped digest finds it by the archived
    part plan and still offers the veto command."""
    from types import SimpleNamespace
    assert _ask(oq, repo) == 0
    archived = PLAN.replace("plans/", "plans/archive/")
    (repo / archived).parent.mkdir(parents=True, exist_ok=True)
    git(repo, "mv", PLAN, archived)
    git(repo, "commit", "-qm", "archive the plan")
    _merge(repo)
    git(repo, "branch", "-D", "7-feature")
    d = oq._dispatch()
    part = SimpleNamespace(branch="7-feature", plans=(PLAN, archived))
    monkeypatch.setattr(d, "_umbrella_policies", lambda _root: {"pkg": SimpleNamespace(parts={"a": part})})
    scoped = oq.digest(repo, umbrella="pkg", now=NOW)
    veto = [i for i in scoped["items"] if i["kind"] == "veto-window"]
    assert len(veto) == 1 and veto[0]["branch"] != "7-feature", scoped
    assert any(c.startswith(f"veto {veto[0]['id']} ") for c in veto[0]["commands"]), veto
