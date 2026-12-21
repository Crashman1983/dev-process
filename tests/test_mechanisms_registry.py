"""The mechanism registry (`docs/process/mechanisms.json`): every enumerable process
mechanism has exactly one entry, and every entry is well formed (stream M, AC-1).

Another stream adds its own keys in one line each: a key added to one of the
enumerations below without a registry entry turns this test red, and the message names it.
"""
from __future__ import annotations

import json
import subprocess
import sys
from pathlib import Path

REGISTRY = "docs/process/mechanisms.json"
KINDS = {"gate", "check", "flag", "required-record", "review-rule", "tier-exception", "shadow-measure"}
AGY_ONLY = {"project_name": "d", "harness": "antigravity", "harnesses": {"claude": False, "antigravity": True}}

# the enumerations, read from the rendered modules in a subprocess (no module of a render
# lands in this interpreter): (registry source family, python expression of the keys)
_ENUMERATE = r"""
import json, sys
sys.dont_write_bytecode = True
sys.path.insert(0, "scripts/process")
import check_plan_structure, dispatch, gate_runner, testing_config
print(json.dumps({
    "gate": sorted(gate_runner.GATES),
    "checks": list(testing_config.CHECK_FLAGS),
    "train": [*testing_config.TRAIN_FLAGS, "adaptive", "max_aboard"],
    "autopilot": [*dispatch.AUTOPILOT_FLAGS, *dispatch.AUTOPILOT_SETTINGS],
    "umbrella": list(dispatch.UMBRELLA_FLAGS),
    "plan_quality": list(check_plan_structure.CHECKS),
}))
"""


def _py(out: Path, code: str) -> subprocess.CompletedProcess:
    return subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True)


def _entries(out: Path) -> list[dict]:
    path = out / REGISTRY
    assert path.is_file(), f"{REGISTRY} is not rendered"
    data = json.loads(path.read_text(encoding="utf-8"))
    assert isinstance(data, dict) and isinstance(data.get("entries"), list), "the registry holds an `entries` list"
    return data["entries"]


def _required_rows(policy: object) -> list[dict]:
    """Every `required_records` row of a policy, wherever its branch nests the block."""
    if isinstance(policy, dict):
        rows = policy.get("required_records")
        found = list(rows) if isinstance(rows, list) else []
        return found + [r for k, v in policy.items() if k != "required_records" for r in _required_rows(v)]
    if isinstance(policy, list):
        return [r for v in policy for r in _required_rows(v)]
    return []


def _count(entries: list[dict], kind: str, source: dict) -> int:
    return sum(1 for e in entries if e.get("kind") == kind and e.get("source") == source)


def test_every_enumerable_mechanism_has_one_entry(render, tmp_path):
    on = render(tmp_path / "on", {"project_name": "d", "modules": {"telemetry": True}})
    off = render(tmp_path / "off", {"project_name": "d"})
    agy = render(tmp_path / "agy", AGY_ONLY)
    for out in (on, off, agy):
        assert (out / REGISTRY).is_file(), f"{out.name}: {REGISTRY} is not rendered"
    entries = _entries(on)
    assert _entries(off) == entries

    r = _py(on, _ENUMERATE)
    assert r.returncode == 0, r.stderr
    keys = json.loads(r.stdout)
    wanted: list[tuple[str, str, dict]] = [("gate", f"gate {g}", {"gate": g}) for g in keys.pop("gate")]
    for family, names in keys.items():
        kind = "check" if family == "plan_quality" else "flag"
        wanted += [(kind, f"{family}.{n}", {"family": family, "key": n}) for n in names]
    for out in (on, agy):  # both branches of model-policy.json.jinja
        policy = json.loads((out / "docs/process/model-policy.json").read_text(encoding="utf-8"))
        rows = _required_rows(policy)
        assert rows, f"{out.name}: no required_records rows found"
        for row in rows:
            src = {"record": {"kind": row["kind"], "when": row["when"]}}
            if ("required-record", f"record {row['kind']} {row['when']}", src) not in wanted:
                wanted.append(("required-record", f"record {row['kind']} {row['when']}", src))
    r = subprocess.run([sys.executable, str(on / "scripts/process/process_kpis.py"), "shadow", "--json"],
                       cwd=on, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    shadow = json.loads(r.stdout)
    assert shadow, "shadow_table names no measure"
    wanted += [("shadow-measure", f"shadow {k}", {"shadow": k}) for k in shadow]

    problems = [f"{label}: {n} entries (kind {kind}, source {json.dumps(src)})"
                for kind, label, src in wanted if (n := _count(entries, kind, src)) != 1]
    assert not problems, "every enumerable mechanism needs exactly one registry entry:\n" + "\n".join(problems)
    # the hand-listed rows without a reader yet
    ids = {e["id"] for e in entries}
    for hand in ("check.fix_streak", "check.baseline_duplicates", "check.tmp_scan", "check.critical_hold",
                 "check.risks", "check.red_evidence", "check.receipt_reuse", "rule.cross_model"):
        assert hand in ids, hand
    cross = next(e for e in entries if e["id"] == "rule.cross_model")
    assert cross["catch"] == "none" and cross["missing"]["catch"] == "per-report launch binding"


def test_every_entry_is_well_formed(render, tmp_path):
    out = render(tmp_path / "on", {"project_name": "d", "modules": {"telemetry": True}})
    entries = _entries(out)
    r = _py(out, "import json, sys\nsys.dont_write_bytecode = True\nsys.path.insert(0, 'scripts/process')\n"
                 "import mechanisms\nprint(json.dumps([sorted(mechanisms.READERS), sorted(mechanisms.ATTRIBUTION)]))")
    assert r.returncode == 0, r.stderr
    readers, attributions = (set(x) for x in json.loads(r.stdout))
    problems = []
    seen: set[str] = set()
    for e in entries:
        eid = e.get("id")
        if not isinstance(eid, str) or not eid:
            problems.append(f"{e}: no id")
            continue
        if eid in seen:
            problems.append(f"{eid}: id twice")
        seen.add(eid)
        missing_keys = sorted({"id", "kind", "default_mode", "source", "catch", "cost", "scope"} - set(e))
        if missing_keys:
            problems.append(f"{eid}: lacks {', '.join(missing_keys)}")
            continue
        if e["kind"] not in KINDS:
            problems.append(f"{eid}: kind {e['kind']!r} is none of {sorted(KINDS)}")
        if not (isinstance(e["scope"], list) and all(isinstance(g, str) and g for g in e["scope"])):
            problems.append(f"{eid}: scope must be a list of globs")
        for field in ("catch", "cost"):
            name = e[field]
            if name == "none":
                writer = (e.get("missing") or {}).get(field)
                if not (isinstance(writer, str) and writer.strip()):
                    problems.append(f"{eid}: {field} none without missing.{field} naming its writer")
            elif name not in readers:
                problems.append(f"{eid}: {field} {name!r} is no reader of mechanisms.READERS")
        if "attribution" in e and e["attribution"] not in attributions:
            problems.append(f"{eid}: attribution {e['attribution']!r} is no reader of mechanisms.ATTRIBUTION")
    assert not problems, "\n".join(problems)
    # review rules and tier exceptions are hand-listed: checked for form only (above)
    assert any(e["kind"] == "review-rule" for e in entries)
    assert any(e["kind"] == "tier-exception" for e in entries)


_KEPT_SHADOW = {"blocker_red_test", "cap2_would_stop", "changed_only_would_drop", "i2_matched_repair"}


def test_shadow_registry_matches_the_four_default_measures(render, tmp_path):
    """Decide by rule (owner): five shadow measures are removed; the registry's `shadow.*`
    entries and the unarmed `shadow --json` keys both equal the four kept names."""
    on = render(tmp_path / "on", {"project_name": "d", "modules": {"telemetry": True}})
    rows = [e for e in _entries(on) if e["kind"] == "shadow-measure" or e["id"].startswith("shadow.")]
    assert sorted(e["id"] for e in rows) == sorted(f"shadow.{k}" for k in _KEPT_SHADOW)
    assert all(e["id"] == f"shadow.{e['source'].get('shadow')}" for e in rows), rows
    registered = {e["source"]["shadow"] for e in rows}
    r = subprocess.run([sys.executable, str(on / "scripts/process/process_kpis.py"), "shadow", "--json"],
                       cwd=on, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert registered == _KEPT_SHADOW
    assert set(json.loads(r.stdout)) == _KEPT_SHADOW


def test_run_identity_entry(render, tmp_path):
    """AC-12 (v2.142): the run-identity slot refusals are an always-on check, blocking like the
    other script checks."""
    out = render(tmp_path / "on", {"project_name": "d", "modules": {}})
    found = [e for e in _entries(out) if e.get("id") == "check.dispatch.run_identity"]
    assert len(found) == 1, f"RED: check.dispatch.run_identity is not registered once — {len(found)} entries"
    [entry] = found
    assert entry["kind"] == "check" and entry["default_mode"] == "blocking"
    assert entry["source"] == {"script": "scripts/process/dispatch.py"}
