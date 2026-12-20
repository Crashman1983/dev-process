"""`scripts/process/mechanisms.py`: one read-only row per registered mechanism — facts,
attribution and missing fields apart, no verdict (stream M, AC-2 … AC-9).

Each test runs the script as a subprocess on a copier render with fixture records and a
real git history, and asserts on `--json`.
"""
from __future__ import annotations

import json
import os
import re
import shutil
import subprocess
import sys
from datetime import datetime, timezone
from pathlib import Path

SCRIPT = "scripts/process/mechanisms.py"
OFF = "telemetry module off"
VERDICT = re.compile(r"\b(?:prove|remove)\b", re.IGNORECASE)
PLAN = ("# Plan\n\nissue: #7\ntier: 2\nplan-session model: claude-opus-5\n\n"
        "## Acceptance criteria\n\n- AC-1: When x, the widget shall answer 42.\n")
RAW = ("SCENARIO 1 OWNER: HELD\nSCENARIO 2 FAIL-OPEN: CONFIRMED — a missing tool reads green\n"
       "PATTERN: no common cause\n")


def _git(root: Path, *args: str) -> str:
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


def _write(root: Path, rel: str, text: str) -> Path:
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _commit(root: Path, msg: str) -> str:
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", msg)
    return _git(root, "rev-parse", "HEAD")


def _repo(render_git, tmp_path: Path, telemetry: bool, **modules) -> Path:
    data = {"project_name": "d", "modules": {"telemetry": telemetry, **modules}}
    return render_git(tmp_path / "r", data)


def _run(out: Path, *args: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, str(out / SCRIPT), *args], cwd=out, capture_output=True, text=True)


def _report(out: Path, *args: str) -> dict:
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    r = _run(out, "--json", *args)
    assert r.returncode == 0, r.stderr
    return json.loads(r.stdout)


def _rows(rep: dict) -> dict[str, dict]:
    return {r["id"]: r for r in rep["rows"]}


def _missing(row: dict) -> dict[str, str]:
    return {m["field"]: m["writer"] for m in row["missing"]}


def _rate(out: Path, report: str, *rates: str) -> None:
    cmd = [sys.executable, str(out / "scripts/process/refute_rated.py"), str(out / report)]
    for rate in rates:
        cmd += ["--rate", rate]
    r = subprocess.run(cmd, cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def _refute_fixture(out: Path) -> None:
    """A plan `widget` on its branch; its refuter report r1 rated by the real tool (one
    CONFIRMED MAJOR NEW, one HELD); a malformed pair (r2: unrated report, broken rated file);
    an unbound pair (`ghost` names no plan)."""
    _git(out, "checkout", "-q", "-b", "7-widget")
    _write(out, ".process-work/plans/2026-10-14-widget.md", PLAN)
    _write(out, "widget.py", "def widget():\n    return 42\n")
    _commit(out, "feat: widget")
    _write(out, ".process-work/reviews/widget-refute-r1.md", RAW)
    _write(out, ".process-work/reviews/ghost-refute-r1.md", RAW)
    _write(out, ".process-work/reviews/widget-refute-r2.md", RAW)
    _commit(out, "review: refuter reports")
    _rate(out, ".process-work/reviews/widget-refute-r1.md", "2 FAIL-OPEN: MAJOR NEW")
    _rate(out, ".process-work/reviews/ghost-refute-r1.md", "2 FAIL-OPEN: MAJOR NEW")
    _write(out, ".process-work/reviews/widget-refute-r2.rated.md", "refute-rated: from `nowhere`\nnot a rating\n")
    _commit(out, "review: rated")


# --- T2 ------------------------------------------------------------------------------------------

def test_telemetry_off_shows_flags_and_refute(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=False)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    # armed first: a policy change after the refute is gate code the refuter never saw (no credit)
    _write(out, "docs/process/model-policy.local.json", json.dumps({"autopilot": {"dwell": True}}))
    _commit(out, "chore: arm dwell")
    _refute_fixture(out)
    r = _run(out, "--json")
    assert r.returncode == 0, r.stderr
    rows = _rows(json.loads(r.stdout))
    dwell = rows["flag.autopilot.dwell"]["flag"]
    assert (dwell["configured"], dwell["effective"]) == (True, True), dwell
    assert rows["flag.autopilot.repair"]["flag"]["effective"] is False
    refute = rows["rule.refute"]
    assert refute["facts"]["n"]["value"] == 1 and refute["facts"]["catches"]["value"] == 1, refute
    for rid in ("gate.kernel", "gate.review", "rule.review.plan", "rule.review.code", "rule.form"):
        assert _missing(rows[rid])["catch"] == OFF, rows[rid]
        assert "catches" not in rows[rid]["facts"]
    assert _missing(rows["gate.kernel"])["cost"] == OFF
    assert _missing(rows["shadow.blocker_red_test"])["inputs"] == OFF
    assert _missing(rows["rule.review.code"])["escapes"] == OFF
    rep = json.loads(r.stdout)
    assert rep["unregistered"] == {"missing": OFF}
    assert rep["class3"]["code_cap"]["missing"] == OFF
    assert rep["followups"] == {"missing": OFF}
    assert not (out / "scripts/process/process_kpis.py").exists()


def test_flag_families_show_source_and_revision(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=False)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    _git(out, "checkout", "-q", "-b", "feature")
    _write(out, "docs/process/plan-structure.local.json", json.dumps({"plan_quality": {"fix_check": True}}))
    _commit(out, "chore: arm fix_check on the branch")
    # working tree, uncommitted: the families read there see it
    _write(out, "docs/process/model-policy.local.json",
           json.dumps({"autopilot": {"tier2_review": True}, "umbrella": {"cap_roll": True}}))
    _write(out, "docs/process/testing.local.json", json.dumps({"checks": {"receipt_binding": True},
                                                               "train": {"adaptive": True, "max_aboard": 6}}))
    rows = _rows(_report(out))
    pq = rows["check.plan_quality.fix_check"]["flag"]
    assert pq["configured"] is True and pq["effective"] is False, pq
    assert pq["revision"] == {"configured": "HEAD", "effective": "main"}, pq
    ap = rows["flag.autopilot.tier2_review"]["flag"]
    assert (ap["configured"], ap["effective"], ap["revision"]) == (True, True, "working-tree policy"), ap
    assert ap["reader"] == "dispatch.autopilot_settings"
    um = rows["flag.umbrella.cap_roll"]["flag"]
    assert (um["configured"], um["effective"], um["reader"]) == (True, True, "dispatch.umbrella_flag"), um
    ck = rows["flag.checks.receipt_binding"]["flag"]
    assert (ck["configured"], ck["effective"], ck["revision"]) == (True, True, "working tree"), ck
    assert ck["reader"] == "testing_config.config_at(root, None)"
    assert rows["flag.checks.reuse_gates"]["flag"]["effective"] is False
    assert rows["flag.train.max_aboard"]["flag"]["effective"] == 6
    assert rows["flag.train.adaptive"]["flag"]["effective"] is True
    for rid in ("flag.autopilot.tier2_review", "flag.checks.receipt_binding", "check.plan_quality.fix_check"):
        assert _missing(rows[rid])["catch"] == "flag snapshot on event rows", rows[rid]


def test_refute_once_records_shared_cross_model_missing(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    _refute_fixture(out)
    # the same round under a dated name as well: still one (work, round)
    shutil.copy(out / ".process-work/reviews/widget-refute-r1.md",
                out / ".process-work/reviews/2026-10-15-widget-refute-r1.md")
    _commit(out, "review: dated copy")
    # finding 2: the plan's issue names the same round (a parseable raw alias with no catch),
    # and round 3's rating lacks its refuted range: no credit, the unrated raw is malformed
    _write(out, ".process-work/reviews/7-refute-r1.md", "SCENARIO 1 OWNER: HELD\nPATTERN: no common cause\n")
    _write(out, ".process-work/reviews/widget-refute-r3.md", RAW)
    _commit(out, "review: aliases")
    _rate(out, ".process-work/reviews/widget-refute-r3.md", "2 FAIL-OPEN: MAJOR NEW")
    r3 = out / ".process-work/reviews/widget-refute-r3.rated.md"
    assert "refuted: base=" in r3.read_text(encoding="utf-8")
    r3.write_text("".join(ln for ln in r3.read_text(encoding="utf-8").splitlines(keepends=True)
                          if not ln.startswith("refuted: ")), encoding="utf-8")
    _commit(out, "review: a rating without its range")
    # one cross-model review launch: the aggregate knows it, no record binds it to a report
    base = _git(out, "rev-parse", "HEAD")
    launch = {"at": datetime.now(timezone.utc).isoformat(), "kind": "review.start", "issue": 7, "work": "7",
              "path": "route", "base": base, "head": base, "reviewer_proof": "argv", "reviewer_model": "gpt-6-sol",
              "authors_unmeasured": 0, "author_models": ["claude-opus-5"], "attempt": "cross", "relation": "cross"}
    code = ("import json, sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, 'scripts/process')\n"
            "import observe_events\nfrom pathlib import Path\n"
            f"assert observe_events.append(Path('.'), json.loads({json.dumps(json.dumps(launch))}))\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    rows = _rows(_report(out))
    refute = rows["rule.refute"]
    assert refute["facts"]["n"]["value"] == 1, refute
    assert refute["facts"]["catches"]["value"] == 1, refute
    assert refute["facts"]["catches"]["confidence"].startswith("confidence: low"), refute
    assert _missing(refute)["cost"] == "refute COST phase"  # catches show although cost is missing
    att = refute["attribution"]
    assert att["status"] == "unattributed" and att["k"] == 3, att
    assert att["reasons"] == {"malformed report": 2, "unbound work": 1}, att
    for rid in ("record.refute.gate_code", "record.refute.tier_from"):
        rec = rows[rid]
        assert rec["evidence"]["shared_with"] == "rule.refute", rec
        assert rec["evidence"]["n"]["value"] == 1 and rec["evidence"]["catches"]["value"] == 1
        assert "catches" not in rec["facts"], rec
        assert _missing(rec)["catch"] == "per-work trigger facts"
    cross = rows["rule.cross_model"]
    assert "catches" not in cross["facts"] and "n" not in cross["facts"], cross  # no cross-model credit
    assert cross["attribution"]["status"] == "unattributed" and cross["attribution"]["attributed"] == 0, cross
    assert cross["attribution"]["reasons"] == {"per-report launch binding": 1}, cross
    assert _missing(cross)["catch"] == "per-report launch binding"


# --- T3 ------------------------------------------------------------------------------------------

def _event(out: Path, gate: str, outcome: str, head: str | None, dirty: bool | None, duration: float = 1.0) -> None:
    common = Path(_git(out, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    row = {"ts": datetime.now(timezone.utc).isoformat(timespec="milliseconds"), "gate": gate, "mode": "block",
           "outcome": outcome, "rc": 0 if outcome == "pass" else 1, "duration_s": duration, "reason": None,
           "head": head, "dirty": dirty, "pushed": None, "branch": "main", "ci": False}
    with (common / "process-gate-events.jsonl").open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(row) + "\n")


def _review_report(out: Path, name: str, header: str, body: str) -> None:
    _write(out, f".process-work/reviews/{name}", header + "\n\n## Findings\n" + body)


def test_rows_separate_attribution_from_missing_fields(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    _write(out, ".process-work/plans/2026-10-14-widget.md", PLAN)
    head = _commit(out, "docs: plan")
    _review_report(out, "7-r1.md", f"review: widget\nwork: #7\nround: 1\nartifact: base={head} head={head}",
                   "FINDING sev=blocker action=fix issue=- at=widget.py:1 the widget answers 41\n"
                   "FINDING sev=blocker action=accept issue=- at=widget.py:2 an accepted one\n")
    _review_report(out, "8-r1.md", "review: gadget\nwork: #8\nround: 1",  # no reviewed head: unbound
                   "FINDING sev=blocker action=fix issue=- at=gadget.py:1 broken\n")
    _commit(out, "review: reports")
    _event(out, "plan-drift", "pass", head, False)
    before = _git(out, "status", "--porcelain", "--ignored")
    entries = json.loads((out / "docs/process/mechanisms.json").read_text(encoding="utf-8"))["entries"]
    rep = _report(out)
    decisions = _run(out, "--decisions")
    assert decisions.returncode == 0, decisions.stderr
    plain = _run(out)
    assert plain.returncode == 0, plain.stderr
    assert _git(out, "status", "--porcelain", "--ignored") == before  # nothing written
    assert not list(out.rglob("__pycache__"))
    assert [r["id"] for r in rep["rows"]] == [e["id"] for e in entries]  # one row per entry
    for r in rep["rows"]:
        assert {"facts", "attribution", "missing"} <= set(r), r["id"]
        assert r["attribution"]["status"] in ("attributed", "unattributed", "n/a"), r
        for name, fact in r["facts"].items():
            assert {"value", "source", "confidence"} <= set(fact), (r["id"], name)
            assert fact["confidence"].startswith("confidence: "), (r["id"], name)
        for m in r["missing"]:
            assert m["writer"], (r["id"], m)
        entry = next(e for e in entries if e["id"] == r["id"])
        if entry["catch"] == "none":
            assert "catches" not in r["facts"] and "n" not in r["facts"], r  # never a 0 for a missing catch
    for text in (json.dumps(rep), decisions.stdout, plain.stdout):
        assert not VERDICT.search(text), VERDICT.search(text)
    # finding 5: the text views carry each number's source and confidence, and the evidence
    assert "rule.refute" in plain.stdout and "source: process_kpis._shadow_reports(code)" in plain.stdout
    assert "confidence: low (n=1<20)" in plain.stdout
    assert "inputs blocker_red_test" in plain.stdout or "inputs:" in plain.stdout
    assert "evidence shared with rule.refute" in plain.stdout
    assert "[follow-ups]" in plain.stdout and "[unregistered] plan-drift: 1 events" in plain.stdout
    rows = _rows(rep)
    code = rows["rule.review.code"]
    assert code["facts"]["n"]["value"] == 1 and code["facts"]["catches"]["value"] == 1, code
    assert code["attribution"] == {"status": "unattributed", "k": 1, "attributed": 1,
                                   "reasons": {"no reviewed head (full SHA)": 1}}, code
    assert "cost" in code["facts"] or "cost" in _missing(code)
    assert code["facts"]["escapes"]["value"] == 0, code
    assert "catches" in rows["rule.form"]["facts"] and _missing(rows["rule.form"])["cost"] == "per-refusal cost"
    shadow = rows["shadow.blocker_red_test"]
    assert "catches" not in shadow["facts"] and shadow["inputs"]["value"]["blockers"] == 3, shadow
    assert {"name": "plan-drift", "events": 1, "attribution": "unattributed — not in registry"} in rep["unregistered"]
    # fail closed: a missing or malformed registry exits 2 with the reason, nothing else does
    registry = out / "docs/process/mechanisms.json"
    registry.write_text('{"entries": [{"id": "x"}]}', encoding="utf-8")
    bad = _run(out, "--json")
    assert bad.returncode == 2 and "mechanisms.json entry 0: needs" in bad.stderr, bad.stderr
    registry.unlink()
    gone = _run(out)
    assert gone.returncode == 2 and "cannot be read" in gone.stderr, gone.stderr
    assert _run(out, "--days", "0").returncode == 2
    # finding 7: malformed registry input of any shape is the exit-2 diagnostic, never a traceback
    good = {"id": "x", "kind": "gate", "default_mode": "blocking", "source": {"gate": "kernel"},
            "catch": "gate.triaged", "cost": "gate.duration", "scope": []}
    none_row = {**good, "catch": "none", "cost": "none", "missing": {"catch": "w", "cost": "w"}}
    for broken in ({"entries": []}, {"entries": [{**good, "catch": []}]}, {"entries": [{**good, "source": None}]},
                   {"entries": [{**good, "kind": ["gate"]}]}, {"entries": [{**good, "missing": []}]},
                   {"entries": [{**none_row, "kind": "flag", "source": {"key": "dwell"}}]},
                   {"entries": [{**none_row, "kind": "flag", "source": {"family": "autopilot"}}]},
                   {"entries": [{**none_row, "kind": "required-record", "source": {"record": "refute"}}]},
                   {"entries": [{**none_row, "kind": "required-record", "source": {"record": {"kind": "refute"}}}]},
                   {"entries": [{**none_row, "kind": "shadow-measure", "source": {"doc": "x"}}]},
                   {"entries": [{**none_row, "kind": "shadow-measure", "source": {"shadow": ""}}]}):
        registry.write_text(json.dumps(broken), encoding="utf-8")
        r = _run(out, "--json")
        assert r.returncode == 2 and r.stderr.startswith("mechanisms: ") and "Traceback" not in r.stderr, \
            (broken, r.stderr)


def test_gate_events_resolve_identity_and_cleanliness(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    h0 = _git(out, "rev-parse", "HEAD")
    _write(out, ".process-work/gate-triage.jsonl",
           json.dumps({"gate": "decision-records", "commit": h0[:7], "category": "unknown"}) + "\n"
           + json.dumps({"gate": "clarification", "commit": h0[:9], "category": "confirmed-defect"}) + "\n")
    _write(out, "scripts/local_ui.py", "print('ok')\n")
    _write(out, "docs/process/gates.local.json",
           json.dumps({"ui-check": {"module": None, "command": ["scripts/local_ui.py"]}}))
    h1 = _commit(out, "chore: a local ui-check")
    (out / "docs/process/gates.local.json").unlink()
    h2 = _commit(out, "chore: the local ui-check goes")
    # (a) the same input X = h2: a dirty pass and a clean failure, against a clean pass and a dirty failure
    _event(out, "kernel", "pass", h2, True, duration=9.0)
    _event(out, "kernel", "fail", h2, False, duration=2.5)
    _event(out, "overlays", "pass", h2, False, duration=1.5)
    _event(out, "overlays", "fail", h2, True, duration=9.0)
    # (b) the local replacement at h1, gone at h2
    _event(out, "ui-check", "pass", h1, False)
    _event(out, "ui-check", "pass", h2, False)
    # (c) a failure without triage, one triaged unknown; (d) one confirmed defect
    _event(out, "review", "fail", h0, False)
    _event(out, "decision-records", "fail", h0, False)
    _event(out, "clarification", "fail", h0, False)
    _event(out, "clarification", "fail", h0, False)  # the same input again: still one catch
    # no head, and a head no commit names
    _event(out, "plan-structure", "fail", None, False)
    _event(out, "product-frame", "pass", "0" * 40, False)
    rows = _rows(_report(out))

    def att(gate: str) -> dict:
        return rows[f"gate.{gate}"]["attribution"]

    def fact(gate: str, name: str):
        return rows[f"gate.{gate}"]["facts"][name]["value"]

    assert att("kernel") == {"status": "unattributed", "k": 2, "attributed": 0,
                             "reasons": {"failure without triage": 1, "run on a dirty or unknown tree": 1}}
    assert att("overlays") == {"status": "unattributed", "k": 1, "attributed": 1,
                               "reasons": {"run on a dirty or unknown tree": 1}}
    assert att("kernel") != att("overlays")
    assert (fact("kernel", "n"), fact("kernel", "cost")) == (0, 0.0)  # an untriaged failure is no input
    assert (fact("overlays", "n"), fact("overlays", "cost")) == (1, 1.5)
    assert att("ui-check") == {"status": "attributed", "attributed": 1}, att("ui-check")
    assert fact("ui-check", "n") == 1
    rep_unreg = _report(out)["unregistered"]
    assert {"name": "ui-check (local gate at its head)", "events": 1,
            "attribution": "unattributed — not in registry"} in rep_unreg
    assert att("review")["reasons"] == {"failure without triage": 1}
    assert att("decision-records")["reasons"] == {"failure triaged unknown": 1}
    assert fact("review", "catches") == 0 and fact("decision-records", "catches") == 0
    assert fact("review", "n") == 0 and fact("decision-records", "n") == 0
    assert att("clarification") == {"status": "attributed", "attributed": 2}, att("clarification")
    assert fact("clarification", "catches") == 1
    assert att("plan-structure")["reasons"] == {"run without a head": 1}
    assert att("product-frame")["reasons"] == {"gate identity unreadable at its head": 1}


# --- T4 ------------------------------------------------------------------------------------------

def _review_line(work, rnd: int, verdict: str) -> str:
    return (f"REVIEW work={work} tier=2 reviewer=r model=m "
            f"independence=bundle,non-implementing verdict={verdict} round={rnd}\n")


def test_class3_beside_recorded_decisions(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    _write(out, ".process-work/journal/2026-12-01.md",
           _review_line(9, 1, "block") + _review_line(9, 2, "block") + _review_line(9, 3, "pass")
           + _review_line(10, 1, "pass") + _review_line(11, 1, "block") + _review_line(11, 2, "pass"))
    _review_report(out, "9-r1.md", "review: widget\nwork: #9\nround: 1",
                   "FINDING sev=blocker action=fix issue=- at=tests/test_x.py:3 tests/test_x.py::test_y is red\n"
                   "FINDING sev=blocker action=fix issue=- at=a.py:3 the helper breaks\n"
                   "FINDING sev=blocker action=fix issue=- at=b.py:1 the other helper breaks\n")
    _commit(out, "journal: rounds")
    r = subprocess.run([sys.executable, str(out / "scripts/process/process_kpis.py"), "shadow", "--json"],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    shadow = json.loads(r.stdout)
    c3 = _report(out)["class3"]
    cap, red = c3["code_cap"], c3["red_test"]
    assert cap["decided"] == "Decided: cap stays 3, measure keeps running"
    assert cap["measure"] == shadow["cap2_would_stop"] == {"works": 3, "would_stop": 1, "passed_later": 1}
    nums = cap["numbers"]
    assert [nums[k]["value"] for k in ("works", "would_stop", "passed_later")] == [3, 1, 1]
    assert nums["works"]["confidence"] == "confidence: low (n=3<20)"
    assert nums["would_stop"]["confidence"] == "confidence: low (n=1<20)"
    assert red["decided"] == "Decided: required field (test or reason), no hard rule"
    assert red["measure"] == shadow["blocker_red_test"] == {"blockers": 3, "with_test": 1, "share": 0.33}
    assert red["label"] == ("blockers whose title or `at=` matches a test-name pattern "
                            "(proxy; not proof of a red test)")
    for fact in red["numbers"].values():
        assert fact["confidence"].startswith("confidence: low (proxy"), fact
    assert [red["numbers"][k]["value"] for k in ("blockers", "with_test", "share")] == [3, 1, 0.33]
    text = json.dumps(c3) + _run(out, "--decisions").stdout
    assert "?" not in text and "recommend" not in text.lower() and "empfohlen" not in text.lower()


def test_decisions_print_the_red_test_ruling(render_git, tmp_path):
    """Decide by rule (owner): the red-test field stays required, with no hard rule."""
    out = _repo(render_git, tmp_path, telemetry=True)
    r = _run(out, "--decisions")
    assert r.returncode == 0, r.stderr
    assert "Decided: required field (test or reason), no hard rule" in r.stdout
    assert "hard rule next release" not in r.stdout


def test_decision_list_numbers_only(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    h0 = _git(out, "rev-parse", "HEAD")
    _write(out, ".process-work/gate-triage.jsonl",
           json.dumps({"gate": "clarification", "commit": h0[:9], "category": "confirmed-defect"}) + "\n")
    _commit(out, "chore: triage")
    _event(out, "clarification", "fail", h0, False)
    _event(out, "kernel", "pass", h0, False)
    _event(out, "kernel", "pass", h0, True)
    r = _run(out, "--decisions")
    assert r.returncode == 0, r.stderr
    md = r.stdout
    parts = ["## 1 · Rows with attributed data", "## 2 · Class 3",
             "## 3 · Unattributed and missing fields, by missing writer"]
    at = [md.index(p) for p in parts]
    assert at == sorted(at), md
    one, two, three = md[at[0]:at[1]], md[at[1]:at[2]], md[at[2]:]
    assert "| id | kind | n | catches | cost | escapes |" in one
    low = "confidence: low (n=1<20)"
    kernel = one.index(f"| gate.kernel | gate | 1 ({low}) | 0 ({low}) | 1.0 s ({low}) |")
    clar = one.index(f"| gate.clarification | gate | 1 ({low}) | 1 ({low}) |")
    assert kernel < clar, one  # zero-catch rows first
    assert "Decided: cap stays 3, measure keeps running" in two
    assert "Decided: required field (test or reason), no hard rule" in two
    assert "### refute COST phase\n\n- rule.refute (cost)" in three
    assert "### per-report launch binding" in three and "- rule.cross_model (catch)" in three
    assert "- gate.kernel: 1 (run on a dirty or unknown tree 1)" in three
    assert not VERDICT.search(md) and "recommend" not in md.lower() and "?" not in md


# --- T5 ------------------------------------------------------------------------------------------

def test_followups_per_merged_work(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    _git(out, "checkout", "-q", "-b", "7-alpha")
    _write(out, ".process-work/plans/2026-10-14-widget.md", PLAN)  # slug `widget`, issue #7
    _write(out, "src/alpha.py", "A = 1\n")
    _commit(out, "feat: alpha (#7)")
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--no-ff", "-m", "train: merge 7-alpha\n\nCloses #7", "7-alpha")
    _review_report(out, "7-r1.md", "review: alpha\nwork: widget\nround: 1",
                   "FINDING sev=minor action=follow-up issue=#40 at=src/alpha.py:1 name the constant\n"
                   "FINDING sev=minor action=follow-up issue=#40 at=src/alpha.py:1 document the constant\n"
                   "FINDING sev=major action=follow-up issue=#40 at=src/alpha.py:1 test the constant\n")
    _commit(out, "review: alpha")
    rep = _report(out)
    assert "followups" in rep, sorted(rep)
    got = rep["followups"]
    assert "works" in got, got
    (work,) = [w for w in got["works"] if w["issue"] == 7]
    assert work["follow_up_issues"]["value"] == 1 and work["refs"] == ["40"], work
    assert work["follow_up_issues"]["confidence"].startswith("confidence: low"), work


# --- code review round 1 --------------------------------------------------------------------

def test_ignored_local_gate_run_is_not_credited_to_template(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    _write(out, ".gitignore", "docs/process/gates.local.json\n")
    _write(out, "scripts/ui_ok.py", "raise SystemExit(0)\n")
    _commit(out, "chore: an ignored overlay path")
    _write(out, "docs/process/gates.local.json",
           json.dumps({"ui-check": {"module": None, "command": ["scripts/ui_ok.py"]}}))
    assert _git(out, "status", "--porcelain") == ""  # the ignored overlay leaves the tree clean
    env = {k: v for k, v in os.environ.items() if k not in ("CI", "PRE_COMMIT_TO_REF")}
    subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py")], cwd=out,
                   capture_output=True, text=True, env=env)
    common = Path(_git(out, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    events = [json.loads(x) for x in (common / "process-gate-events.jsonl").read_text().splitlines()]
    ui = [e for e in events if e["gate"] == "ui-check"]
    assert ui and all(e["dirty"] is False for e in ui), ui
    rows = _rows(_report(out))
    att = rows["gate.ui-check"]["attribution"]
    assert att["status"] == "unattributed" and att.get("attributed") == 0, att
    assert att["reasons"] == {"gate identity unproven: the local overlay path is ignored": len(ui)}, att
    assert rows["gate.ui-check"]["facts"]["n"]["value"] == 0
    assert rows["gate.kernel"]["attribution"]["status"] == "attributed"  # a core gate cannot be replaced


def test_review_with_nonexistent_reviewed_head_is_unattributed(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    _write(out, ".process-work/plans/2026-10-14-widget.md", PLAN)
    head = _commit(out, "docs: plan")
    ghost = "0" * 40
    _review_report(out, "7-r1.md", f"review: widget\nwork: #7\nround: 1\nartifact: base={head} head={ghost}",
                   "FINDING sev=blocker action=fix issue=- at=widget.py:1 phantom\n")
    _review_report(out, "99-r1.md", f"review: x\nwork: anything-goes\nround: 1\nartifact: base={head} head={head}",
                   "FINDING sev=blocker action=fix issue=- at=x.py:1 unbound\n")
    _review_report(out, "7-r2.md", f"review: widget\nwork: #7\nround: 2\nartifact: base={head} head={head}",
                   "FINDING sev=blocker action=fix issue=- at=widget.py:1 real\n")
    _commit(out, "review: reports")
    code = _rows(_report(out))["rule.review.code"]
    assert code["facts"]["n"]["value"] == 1 and code["facts"]["catches"]["value"] == 1, code
    assert code["attribution"]["reasons"] == {"reviewed head is no commit": 1, "work binds no plan": 1}, code
    md = _run(out, "--decisions").stdout
    assert "| rule.review.code | review-rule | 1 (" in md


def test_unreadable_fix_history_is_not_zero_escapes(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    _write(out, "src/a.py", "X = 1\nY = 2\n")
    _write(out, "docs/überblick.md", "eins\nzwei\n")
    _commit(out, "feat: a")
    _git(out, "checkout", "-q", "-b", "7-fix")
    _write(out, "src/a.py", "X = 3\nY = 2\n")
    _commit(out, "fix: a reads 3 (#7)")
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--no-ff", "-m", "train: merge 7-fix\n\nCloses #7", "7-fix")
    # a fix to a path git quotes in its plain output (non-ASCII): matched by its real name
    _git(out, "checkout", "-q", "-b", "8-docs")
    _write(out, "docs/überblick.md", "drei\nzwei\n")
    _commit(out, "fix: overview reads drei (#8)")
    _git(out, "checkout", "-q", "main")
    _git(out, "merge", "-q", "--no-ff", "-m", "train: merge 8-docs\n\nCloses #8", "8-docs")
    fake = tmp_path / "bin"
    fake.mkdir()
    real = shutil.which("git")
    (fake / "git").write_text(f'#!/bin/sh\nfor a in "$@"; do [ "$a" = blame ] && exit 128; done\nexec {real} "$@"\n')
    (fake / "git").chmod(0o755)
    env = {**os.environ, "PATH": f"{fake}{os.pathsep}{os.environ['PATH']}"}
    r = subprocess.run([sys.executable, str(out / SCRIPT), "--json"], cwd=out, capture_output=True, text=True,
                       env=env)
    assert r.returncode == 0, r.stderr
    blind = _rows(json.loads(r.stdout))
    for rid in ("rule.review.code", "rule.review.plan"):
        escapes = blind[rid]["facts"]["escapes"]
        assert isinstance(escapes["value"], str) and escapes["value"].startswith("unknown ("), (rid, escapes)
    assert _rows(_report(out))["rule.review.code"]["facts"]["escapes"]["value"] == 0  # readable: zero


def test_form_row_counts_attributed_chains_only(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    head = _git(out, "rev-parse", "HEAD")
    row = {"at": datetime.now(timezone.utc).isoformat(), "kind": "attest", "outcome": "refused", "mode": "strict", "head": head, "codes": []}
    code = ("import json, sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, 'scripts/process')\n"
            "import observe_events\nfrom pathlib import Path\n"
            f"assert observe_events.append(Path('.'), json.loads({json.dumps(json.dumps(row))}))\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    form = _rows(_report(out))["rule.form"]
    assert form["attribution"]["status"] == "unattributed" and form["attribution"]["attributed"] == 0, form
    assert "| rule.form |" not in _run(out, "--decisions").stdout
    # one bound chain beside the workless observation: the chain stays attributed, the observation not
    bound = {**row, "work": "7", "outcome": "written"}
    code = code.replace(json.dumps(json.dumps(row)), json.dumps(json.dumps(bound)))
    r = subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    form = _rows(_report(out))["rule.form"]
    assert form["facts"]["n"]["value"] == 1, form
    assert form["attribution"]["attributed"] == 1 and form["attribution"]["k"] == 1, form
    assert "| rule.form |" in _run(out, "--decisions").stdout


def test_form_attribution_uses_one_observation_snapshot(render_git, tmp_path):
    """A workless observation appended while the report reads must never credit a chain."""
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    fake = {"chains": 1, "unattributed": 1, "by_entry": {}}
    driver = ("import json, sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, 'scripts/process')\n"
              "import process_kpis\nread = []\n"
              f"def table(*a, **k):\n    read.append(1)\n    return json.loads({json.dumps(json.dumps(fake))})\n"
              "process_kpis.attest_table = table\n"
              "import mechanisms\nfrom pathlib import Path\n"
              "# the workless observation lands after the table was read: the race\n"
              "mechanisms._workless_observations = lambda ctx: 1 if read else 0\n"
              "rep = mechanisms.report(Path('.').resolve())\n"
              "print(json.dumps(rep, default=mechanisms._plain))\n")
    r = subprocess.run([sys.executable, "-c", driver], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    form = _rows(json.loads(r.stdout))["rule.form"]
    assert form["attribution"]["attributed"] == 0 and form["attribution"]["status"] == "unattributed", form


def test_review_cost_views_label_estimate_and_missing_rounds(render_git, tmp_path):
    out = _repo(render_git, tmp_path, telemetry=True)
    assert (out / SCRIPT).is_file(), f"{SCRIPT} is not rendered"
    _write(out, ".process-work/plans/2026-10-14-widget.md", PLAN)
    head = _commit(out, "docs: plan")
    _review_report(out, "7-r1.md", f"review: widget\nwork: #7\nround: 1\nartifact: base={head} head={head}",
                   "FINDING sev=blocker action=fix issue=- at=widget.py:1 the widget answers 41\n")
    _commit(out, "review: report")
    # enough estimated rounds that a direct reading would print high confidence
    fake = {"code_round_tokens": [{"issue": 7, "round": i, "tokens": 10} for i in range(1, 26)],
            "code_rounds_without_cost": 4, "code_round_cost_quality": "estimated by recorded run order"}
    driver = ("import json, sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, 'scripts/process')\n"
              f"import process_kpis\nprocess_kpis.yield_table = lambda root: json.loads({json.dumps(json.dumps(fake))})\n"
              "import mechanisms\nfrom pathlib import Path\nrep = mechanisms.report(Path('.').resolve())\n"
              "print(json.dumps({'json': rep, 'text': mechanisms.text(rep), 'md': mechanisms.decisions(rep)},"
              " default=mechanisms._plain))\n")
    r = subprocess.run([sys.executable, "-c", driver], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    got = json.loads(r.stdout)
    cost = _rows(got["json"])["rule.review.code"]["facts"]["cost"]
    assert cost["value"] == 250 and cost["confidence"].startswith("confidence: low (proxy"), cost
    for view in (got["text"], got["md"]):
        line = next(ln for ln in view.splitlines() if "250 tokens" in ln)
        assert "estimated by recorded run order" in line and "4 rounds without cost" in line, line
        assert "confidence: low (proxy" in line, line


# --- continue (#558): the cohort comparison, numbers only ------------------------------------------

CONTINUE_ENTRY = {"id": "flag.autopilot.continue", "kind": "flag", "default_mode": "off",
                  "source": {"family": "autopilot", "key": "continue"}, "catch": "none", "cost": "continue.compare",
                  "missing": {"catch": "flag snapshot on event rows", "cost": "dispatch continue ledger"}, "scope": []}


def _continue_repo(render_git, tmp_path: Path) -> Path:
    out = _repo(render_git, tmp_path, telemetry=True)
    reg = out / "docs/process/mechanisms.json"
    data = json.loads(reg.read_text(encoding="utf-8"))
    data["entries"] = [e for e in data["entries"] if e["id"] != CONTINUE_ENTRY["id"]] + [CONTINUE_ENTRY]
    reg.write_text(json.dumps(data), encoding="utf-8")
    _commit(out, "chore: register the continue comparison")
    return out


def _launch_rows(out: Path, *rows: tuple) -> None:
    common = Path(_git(out, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    path = common / "process-dispatch" / "continue.jsonl"
    path.parent.mkdir(parents=True, exist_ok=True)
    with path.open("a", encoding="utf-8") as fh:
        for issue, branch, cohort in rows:
            fh.write(json.dumps({"kind": "launch", "cohort": cohort, "reason": None, "session": None,
                                 "issue": issue, "branch": branch, "launch_id": "0" * 32, "ts": 1.0}) + "\n")


def _code_report(out: Path, issue: int, rnd: int, *findings: str, head: str | None = None,
                 name: str | None = None) -> None:
    artifact = f"\nartifact: head={head}" if head else ""
    _review_report(out, name or f"{issue}-r{rnd}.md", f"review: x\nwork: #{issue}\nround: {rnd}{artifact}",
                   "".join(f"FINDING sev={sev} action=fix issue=- at=a.py:{i} finding {i}\n"
                           for i, sev in enumerate(findings, 1)))


def _found_usage(out: Path, tmp_path: Path, issue: int, branch: str) -> None:
    """A phase record and its transcript inside the phase window, as `start` and Claude Code write them."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("dispatch_for_usage", out / "scripts/process/dispatch.py")
    d = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(d)
    wt, t0 = tmp_path / f"wt-{issue}", 1_800_000_000
    with (out / ".git/info/exclude").open("a") as fh:
        fh.write("docs/process/model-policy.local.json\n")
    _write(out, "docs/process/model-policy.local.json", json.dumps({"transcripts": "{worktree}/t/*.jsonl"}))
    d._write_record(out, branch, {"branch": branch, "issue": issue, "phase": "execute", "started": t0,
                                  "worktree": str(wt)})
    d._close_window(Path(_git(out, "rev-parse", "--path-format=absolute", "--git-common-dir"))
                    / "process-dispatch" / "phases", issue, branch, t0 + 200)
    stamp = datetime.fromtimestamp(t0 + 10, tz=timezone.utc).isoformat().replace("+00:00", "Z")
    _write(wt, "t/main.jsonl", json.dumps({"timestamp": stamp, "message": {
        "id": "m1", "model": "claude-opus-5", "usage": {"input_tokens": 500, "cache_read_input_tokens": 4000,
                                                         "cache_creation_input_tokens": 300, "output_tokens": 50}},
        "requestId": "r1"}) + "\n")
    (Path(_git(out, "rev-parse", "--path-format=absolute", "--git-common-dir"))
     / "process-dispatch" / f"{branch}.json").unlink()  # the phase history stays, the record went


def _cohorts(out: Path) -> dict:
    row = _rows(_report(out))["flag.autopilot.continue"]
    assert "cost" in row["facts"], row
    return row["facts"]["cost"]["value"]


def test_continue_comparison_distinguishes_baseline_retry_and_missing_usage(render_git, tmp_path):
    """AC-13: the comparison gives the continued, refused-then-fresh and fresh cohorts; flag-off
    work is a `missing` cohort naming its writer; usage that cannot be found reads missing (no
    number, the excluded n beside it), never 0."""
    out = _continue_repo(render_git, tmp_path)
    flag_off = _rows(_report(out))["flag.autopilot.continue"]
    assert "cost" not in flag_off["facts"]
    assert _missing(flag_off)["cost"] == "no ledger rows (writer: dispatch continue ledger, armed only)"
    _launch_rows(out, (11, "11-a", "continued"), (12, "12-b", "refused"), (12, "12-b", "fresh-ineligible"),
                 (13, "13-c", "resume-failed"), (14, "14-d", "fresh-ineligible"), (15, "15-e", "continued"))
    for issue in (11, 12, 13, 14, 15):
        _code_report(out, issue, 1, "blocker")
    _commit(out, "review: reports")
    _found_usage(out, tmp_path, 15, "15-e")
    c = _cohorts(out)
    found = c.pop("continued")
    assert found["n"] == 2 and found["excluded_usage"] == 1, found  # #11 has no phase record: excluded
    assert (found["output_tokens"], found["tokens"], found["wall_seconds"]) == (50, 4850, 200), found
    assert [m["work"] for m in found["missing"] if m["field"] == "usage"] == ["#11 11-a"]
    c["continued"] = {**found, "n": 1}
    assert {k: v.get("n") for k, v in c.items()} == {"continued": 1, "refused-then-fresh": 2, "fresh": 1,
                                                     "flag-off": None}
    assert c["flag-off"] == {"missing": "no ledger rows (writer: dispatch continue ledger, armed only)"}
    for name in ("refused-then-fresh", "fresh"):
        cohort = c[name]
        assert cohort["tokens"] is None and cohort["wall_seconds"] is None, cohort  # missing, not 0
        assert cohort["excluded_usage"] == cohort["n"]
        assert {m["reason"] for m in cohort["missing"] if m["field"] == "usage"} == {"no phase record"}
        assert cohort["blockers"] == cohort["n"]
        assert cohort["rounds"] is None and cohort["excluded_rounds"] == cohort["n"]  # no phase history


def test_continue_comparison_reports_review_findings_by_cohort(render_git, tmp_path):
    """AC-14: two cohorts with equal rounds and different review blockers and findings report
    different finding counts."""
    out = _continue_repo(render_git, tmp_path)
    _launch_rows(out, (21, "21-a", "continued"), (22, "22-b", "fresh-ineligible"))
    _code_report(out, 21, 1, "blocker", "major", "minor")
    _code_report(out, 22, 1, "minor")
    _commit(out, "review: reports")
    _starts(out, 21, "21-a", "plan", "review", "execute", "review")
    _starts(out, 22, "22-b", "plan", "review", "execute", "review")
    c = _cohorts(out)
    assert c["continued"]["rounds"] == c["fresh"]["rounds"] == 1
    assert (c["continued"]["blockers"], c["continued"]["findings"]) == (1, 3)
    assert (c["fresh"]["blockers"], c["fresh"]["findings"]) == (0, 1)


def test_continue_comparison_counts_branch_review_before_integration(render_git, tmp_path):
    """AC-19: a work whose review reports are not reachable from the integration checkout (still
    on its branch) counts as missing findings, named — never as zero."""
    out = _continue_repo(render_git, tmp_path)
    _launch_rows(out, (31, "31-a", "continued"), (32, "32-b", "continued"))
    _code_report(out, 31, 1, "blocker")
    _commit(out, "review: the merged work's report")
    _git(out, "checkout", "-q", "-b", "32-b")
    _code_report(out, 32, 1, "blocker", "blocker")
    _commit(out, "review: on the branch only")
    _git(out, "checkout", "-q", "main")
    c = _cohorts(out)["continued"]
    assert c["n"] == 2 and c["blockers"] == 1 and c["findings"] == 1 and c["excluded_findings"] == 1
    assert [m for m in c["missing"] if m["field"] == "findings"] == [
        {"work": "#32 32-b", "field": "findings",
         "reason": "no review report of this work is reachable from the integration checkout"}]


def _starts(out: Path, issue: int, branch: str, *phases: str) -> None:
    """The phase history of `issue` on `branch`: one start per phase, in order, as `start` notes it."""
    import importlib.util

    spec = importlib.util.spec_from_file_location("dispatch_for_starts", out / "scripts/process/dispatch.py")
    d = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(d)
    phases_dir = Path(_git(out, "rev-parse", "--path-format=absolute", "--git-common-dir")) / "process-dispatch" / "phases"
    for i, phase in enumerate(phases):
        d._note_phase(phases_dir, issue, branch, {"phase": phase, "started": 1_800_000_000 + 100 * i})


def test_continue_comparison_matches_reports_by_issue_and_branch(render_git, tmp_path):
    """Review r1 finding 5a: two branches of one issue in two cohorts — a report reviewed on one
    branch counts for that branch only; the other lists its findings missing, never borrowed."""
    out = _continue_repo(render_git, tmp_path)
    _git(out, "checkout", "-q", "-b", "41-a")
    _write(out, "a.txt", "a\n")
    head = _commit(out, "feat: the continued branch's work")
    _git(out, "checkout", "-q", "main")
    _git(out, "branch", "41-b")
    _launch_rows(out, (41, "41-a", "continued"), (41, "41-b", "fresh-ineligible"))
    _code_report(out, 41, 1, "blocker", "major", head=head)
    _commit(out, "review: the report of 41-a")
    c = _cohorts(out)
    assert (c["continued"]["blockers"], c["continued"]["findings"]) == (1, 2), c["continued"]
    assert c["fresh"]["findings"] is None and c["fresh"]["excluded_findings"] == 1, c["fresh"]
    assert [m["work"] for m in c["fresh"]["missing"] if m["field"] == "findings"] == ["#41 41-b"]


def test_continue_comparison_counts_code_review_starts_as_rounds(render_git, tmp_path):
    """Review r1 finding 5b: rounds are the code-review starts after the first execute (the phase
    history), not the highest report round; without that history they read missing."""
    out = _continue_repo(render_git, tmp_path)
    _launch_rows(out, (51, "51-a", "continued"), (52, "52-b", "continued"))
    _starts(out, 51, "51-a", "plan", "review", "execute", "review", "execute", "review")
    _code_report(out, 51, 5, "minor")
    _code_report(out, 52, 3, "minor")
    _commit(out, "review: reports")
    c = _cohorts(out)["continued"]
    assert c["rounds"] == 2 and c["excluded_rounds"] == 1, c
    assert [m["work"] for m in c["missing"] if m["field"] == "rounds"] == ["#52 52-b"]
