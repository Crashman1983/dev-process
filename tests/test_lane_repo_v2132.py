"""A host repo observation reaches the tower without cleanup debt."""
import os
import sys

import pytest

from _helpers import load_script
from test_lane_delta_push import Src, _git, _no_autogc, _packs, _repo, _shim
from test_lane_remote import PROC, Rig, _lane_mod


@pytest.mark.parametrize("shape", ["web", "lib-remote"])
def test_repo_finding_round_trip(tmp_path, monkeypatch, shape):
    # Keep the inventory stable through the existing geometric-roll route.
    shim = _shim(tmp_path, 'if [ "$1" = --version ]; then echo "git version 2.31.0"; exit 0; fi')
    cfg = {"areas": {"ui": ["ui/**"]}} if shape == "web" else None
    rig = Rig(tmp_path, lane={"host_env": {"PATH": f"{shim}:{os.environ['PATH']}"}}, cfg=cfg)
    root = _repo(rig)
    _git(_no_autogc(root), "config", "receive.unpackLimit", "1")
    source = Src(tmp_path, root)
    lane = _lane_mod()
    tower = load_script(PROC / "tower.py")
    monkeypatch.setitem(sys.modules, "lane", lane)
    monkeypatch.setattr(tower, "FINDING_SOURCES", (("lane", "cleanup_findings", 0, 2),))
    for _ in range(lane.DOCTOR_PACK_THRESHOLD + 2):
        source.pack(1)
    first, *_ = sorted(_packs(root))
    (root / "objects/pack" / first).with_suffix(".keep").touch()

    def run():
        result = rig.run("true")
        assert result.returncode == 0, result.stdout + result.stderr

    def findings():
        return tower.source_findings(rig.proj)

    run()
    before = tower.lanes(rig.proj)
    ledger = lane.ledger_path(rig.proj, "full")
    assert ledger.is_file()
    rec = lane._ledger_read(ledger)
    eligible = len(_packs(root)) - 1
    assert (rec["repo"]["eligible"], rec["repo"]["total"]) == (eligible, eligible + 1)
    assert rec["repo"]["time"] > 0
    assert rec["owed"] == rec["leftovers"] == rec["leftovers_alive"] == []
    [row] = findings()
    assert row["kind"] == "lane-repo" and row["severity"] == "low"
    assert f"{eligible} eligible / {eligible + 1} packs" in row["what"]
    assert "doctor --lane full" in row["because"]

    backoff = rig.rroot / "repo.maintain.backoff"
    backoff.touch()
    run()
    assert lane._ledger_read(ledger)["repo"] == rec["repo"]
    assert findings() == [row]

    backoff.unlink()
    for pack in _packs(root):
        (root / "objects/pack" / pack).with_suffix(".keep").touch()
    run()
    assert lane._ledger_read(ledger)["repo"]["eligible"] <= lane.DOCTOR_PACK_THRESHOLD
    assert findings() == []
    assert tower.lanes(rig.proj) == before
