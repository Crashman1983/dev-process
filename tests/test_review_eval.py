import hashlib
import json
import subprocess
import sys

import pytest


ARTIFACT = "a" * 40


def _json(path, value):
    path.write_text(json.dumps(value), encoding="utf-8")


@pytest.fixture
def calibration(render, tmp_path):
    root = render(tmp_path / "project", {"project_name": "d", "modules": {}})
    cases = tmp_path / "calibration"
    cases.mkdir()
    _json(root / "eval.local.json", {"cases_dir": "../calibration"})
    return root, cases


def _case(cases, case_id, *properties, held_out=False):
    path = cases / f"{case_id}.json"
    _json(path, {
        "id": case_id, "ref": "main", "artifact": ARTIFACT, "paths": ["src/item.py"],
        "expected": [{"property": prop, "severity": "major"} for prop in properties],
        "held_out": held_out,
    })
    return path


def _cli(root, *args):
    return subprocess.run(
        [sys.executable, str(root / "scripts/process/review_eval.py"), *args],
        cwd=root, capture_output=True, text=True, timeout=30,
    )


def _ok(root, *args):
    result = _cli(root, *args)
    assert result.returncode == 0, result.stderr
    return json.loads(result.stdout)


def _run(root, case, family, *properties, verdict="block"):
    report = root / "report.md"
    raw = f"review: example\nverdict: {verdict}\n\n" + "".join(
        f"- FINDING sev=major action=fix rule={prop} A finding about {prop}\n"
        for prop in properties
    )
    report.write_bytes(raw.encode())
    receipt = _ok(root, "run", case, "--artifact", ARTIFACT, "--family", family,
                  "--report", str(report))
    assert receipt["report_sha256"] == hashlib.sha256(raw.encode()).hexdigest()
    assert receipt["unblinded"] is True
    return receipt


def test_receipts_pairs_duplicates_unblinded(calibration):
    root, cases = calibration
    paired = _case(cases, "case-1", "a", "b", "c", "d", held_out=True)
    partial = _case(cases, "case-2", "e")
    _run(root, "case-1", "codex", "b", "c", "d")
    updated = _run(root, "case-1", "codex", "a", "c", "noise")
    assert updated["duplicates"] == 1
    assert updated["hits"] == ["a", "c"]
    assert updated["misses"] == ["b", "d"]
    assert updated["false_alarms"] == ["noise"]
    assert updated["inconclusive"] is False
    _run(root, "case-1", "claude", "b", "c")
    marked = _ok(root, "mark", "case-1", ARTIFACT, "claude", "c", "miss")
    assert marked["hits"] == ["b"]
    assert marked["misses"] == ["a", "c", "d"]
    assert marked["unblinded"] is True
    _run(root, "case-2", "codex", "e")
    assert _run(root, "case-2", "claude", verdict="inconclusive")["inconclusive"] is True
    assert len(list((cases / "receipts").glob("*.json"))) == 4

    # Summary is reproducible with only receipts. Reports and expected answers may move.
    paired.unlink()
    partial.unlink()
    (root / "report.md").unlink()
    summary = _ok(root, "summary")
    assert summary["unblinded"] is True
    assert summary["duplicates"] == 1
    assert summary["complete_pairs"] == 1
    assert summary["incomplete_pairs"] == 1
    assert summary["complete_held_out_pairs"] == 1
    assert summary["families"]["codex"] == {
        "receipts": 2, "hits": 3, "misses": 2, "false_alarms": 1,
        "inconclusive": 0, "joint_misses": 1, "single_misses": 1, "unblinded": True,
    }
    assert summary["families"]["claude"]["inconclusive"] == 1
    assert summary["families"]["claude"]["single_misses"] == 2
    assert summary["families"]["claude"]["unblinded"] is True
    assert summary["pairs"] == [{
        "case": "case-1", "artifact": ARTIFACT, "families": ["claude", "codex"],
        "joint_misses": ["d"], "single_misses": {"claude": ["a", "c"], "codex": ["b"]},
        "held_out": True, "unblinded": True,
    }]


def test_summary_names_and_excludes_bad_receipts(calibration):
    root, cases = calibration
    _case(cases, "case-1", "a")
    _run(root, "case-1", "codex", "a")
    receipts = cases / "receipts"
    (receipts / "unreadable.json").mkdir()
    (receipts / "broken-json.json").write_text("{", encoding="utf-8")
    result = _cli(root, "summary")
    assert result.returncode == 0, result.stderr
    assert "unreadable.json" in result.stderr
    assert "broken-json.json" in result.stderr
    summary = json.loads(result.stdout)
    assert summary["families"]["codex"]["receipts"] == 1
    assert summary["complete_pairs"] == 0
    assert summary["incomplete_pairs"] == 1


def test_summary_refuses_invalid_schema(calibration):
    root, cases = calibration
    _case(cases, "case-1", "a")
    receipt = _run(root, "case-1", "codex", "a")
    path, = (cases / "receipts").glob("*.json")
    _json(path, {**receipt, "inconclusive": "false"})
    result = _cli(root, "summary")
    assert result.returncode == 2 and path.name in result.stderr and "schema" in result.stderr
    assert result.stdout == ""


def test_pairs_require_same_scoring_oracle(calibration):
    root, cases = calibration
    path = _case(cases, "case-1", "a", "b", held_out=True)
    codex = _run(root, "case-1", "codex", "a")
    case = json.loads(path.read_text(encoding="utf-8"))
    case["expected"][0]["severity"] = "blocker"
    _json(path, case)
    claude = _run(root, "case-1", "claude", "a")
    path.unlink()

    summary = _ok(root, "summary")
    assert summary["complete_pairs"] == 0
    assert summary["incomplete_pairs"] == 1
    assert codex["oracle_sha256"] != claude["oracle_sha256"]

    case["expected"].reverse()
    _json(path, case)
    refreshed = _run(root, "case-1", "codex", "a")
    assert refreshed["oracle_sha256"] == claude["oracle_sha256"]
    assert refreshed["duplicates"] == 1
    assert _ok(root, "summary")["complete_pairs"] == 1

    case["held_out"] = False
    _json(path, case)
    assert _run(root, "case-1", "codex", "a")["oracle_sha256"] != claude["oracle_sha256"]
    assert _ok(root, "summary")["incomplete_pairs"] == 1


def test_receipts_without_an_oracle_digest_can_be_replaced(calibration):
    root, cases = calibration
    _case(cases, "case-1", "a")
    _run(root, "case-1", "claude", "a")
    row = _run(root, "case-1", "codex", "a")
    path = next(path for path in (cases / "receipts").glob("*.json")
                if json.loads(path.read_text(encoding="utf-8"))["family"] == "codex")
    row.pop("oracle_sha256", None)
    _json(path, row)
    assert _ok(root, "summary")["incomplete_pairs"] == 1
    assert _run(root, "case-1", "codex", "a")["duplicates"] == 1
    assert _ok(root, "summary")["complete_pairs"] == 1


@pytest.mark.parametrize("header", [
    "artifact: invalid\n",
    f"artifact: base={ARTIFACT}\n",
    "artifact: head=\n",
    f"artifact: head={ARTIFACT}\n- **Artifact**: head={ARTIFACT}\n",
])
def test_run_refuses_invalid_explicit_report_artifact(calibration, header):
    root, cases = calibration
    _case(cases, "case-1", "a")
    report = root / "report.md"
    report.write_text(f"verdict: pass\n{header}\n", encoding="utf-8")
    args = ("run", "case-1", "--artifact", ARTIFACT, "--family", "codex", "--report", str(report))
    invalid = _cli(root, *args)
    assert invalid.returncode == 2 and "artifact" in invalid.stderr
    assert not (cases / "receipts").exists()

    report.write_text(f"verdict: pass\nartifact: head={ARTIFACT}\n\n", encoding="utf-8")
    assert _ok(root, *args)["inconclusive"] is False


def test_run_binds_case_and_ignores_fenced_finding(calibration):
    root, cases = calibration
    _case(cases, "case-1", "wrong-severity", "Named property", "quoted")
    report = root / "report.md"
    report.write_text(
        "verdict: block\n\n"
        "FINDING sev=minor action=fix rule=wrong-severity Different severity\n"
        "FINDING sev=major action=fix Named property\n"
        "```markdown\nFINDING sev=major action=fix rule=quoted Quoted\n```\n",
        encoding="utf-8",
    )
    args = ("run", "case-1", "--family", "codex", "--report", str(report), "--artifact")
    wrong = _cli(root, *args, "b" * 40)
    assert wrong.returncode == 2 and "artifact" in wrong.stderr
    assert not (cases / "receipts").exists()
    score = _ok(root, *args, ARTIFACT)
    assert score["hits"] == ["Named property"]
    assert score["misses"] == ["quoted", "wrong-severity"]
    assert score["false_alarms"] == ["wrong-severity"]
    invalid = _cli(root, "mark", "case-1", ARTIFACT, "codex", "unknown", "hit")
    assert invalid.returncode == 2 and "unknown" in invalid.stderr


def test_config_and_case_schema_are_required(calibration):
    root, cases = calibration
    config = root / "eval.local.json"
    config.unlink()
    missing = _cli(root, "summary")
    assert missing.returncode == 2 and "eval.local.json" in missing.stderr
    _json(config, {"cases_dir": "."})
    inside = _cli(root, "summary")
    assert inside.returncode == 2 and "outside" in inside.stderr
    _json(config, {"cases_dir": "../calibration"})
    _json(cases / "bad.json", {"id": "bad", "artifact": ARTIFACT})
    bad = _cli(root, "run", "bad", "--artifact", ARTIFACT, "--family", "codex",
               "--report", str(root / "absent.md"))
    assert bad.returncode == 2 and "bad.json" in bad.stderr and "schema" in bad.stderr
