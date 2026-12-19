"""`scripts/process/mechanisms.py`: one read-only row per registered mechanism — facts,
attribution and missing fields apart, no verdict (stream M, AC-2 … AC-9).

Each test runs the script as a subprocess on a copier render with fixture records and a
real git history, and asserts on `--json`.
"""
from __future__ import annotations

import json
import shutil
import subprocess
import sys
from pathlib import Path

SCRIPT = "scripts/process/mechanisms.py"
OFF = "telemetry module off"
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
    _refute_fixture(out)
    _write(out, "docs/process/model-policy.local.json", json.dumps({"autopilot": {"dwell": True}}))
    _commit(out, "chore: arm dwell")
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
    rows = _rows(_report(out))
    refute = rows["rule.refute"]
    assert refute["facts"]["n"]["value"] == 1, refute
    assert refute["facts"]["catches"]["value"] == 1, refute
    assert refute["facts"]["catches"]["confidence"].startswith("confidence: low"), refute
    assert _missing(refute)["cost"] == "refute COST phase"  # catches show although cost is missing
    att = refute["attribution"]
    assert att["status"] == "unattributed" and att["k"] == 2, att
    assert att["reasons"] == {"malformed report": 1, "unbound work": 1}, att
    for rid in ("record.refute.gate_code", "record.refute.tier_from"):
        rec = rows[rid]
        assert rec["evidence"]["shared_with"] == "rule.refute", rec
        assert rec["evidence"]["n"]["value"] == 1 and rec["evidence"]["catches"]["value"] == 1
        assert "catches" not in rec["facts"], rec
        assert _missing(rec)["catch"] == "per-work trigger facts"
    cross = rows["rule.cross_model"]
    assert "catches" not in cross["facts"] and cross["attribution"]["status"] == "n/a", cross
    assert _missing(cross)["catch"] == "per-report launch binding"
