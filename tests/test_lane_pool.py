"""v2.106 P7: multi-slot lanes and macOS iOS Simulator pool."""
from __future__ import annotations

import importlib.machinery
import importlib.util
import json
import os
import subprocess
import sys
import time
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"


def _load(name: str):
    if str(PROC) not in sys.path:
        sys.path.insert(0, str(PROC))
    path = PROC / f"{name}.py"
    if not path.is_file():
        matches = list(PROC.glob(f"*{name}.py*"))
        assert matches, f"missing template script for {name}"
        path = matches[0]
    loader = importlib.machinery.SourceFileLoader(f"_p7_{name}", str(path))
    spec = importlib.util.spec_from_file_location(f"_p7_{name}", path, loader=loader)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_testing_config_validates_lane_slots_and_resources():
    tc = _load("testing_config")
    cfg = tc.parse({"lanes": {"ios-sim": {"wait": 60, "slots": 3}}})
    assert cfg["lanes"]["ios-sim"]["slots"] == 3
    cfg2 = tc.parse({"lanes": {"ios-sim": {"wait": 60, "resources": ["sim-a", "sim-b"]}}})
    assert cfg2["lanes"]["ios-sim"]["slots"] == 2
    assert cfg2["lanes"]["ios-sim"]["resources"] == ["sim-a", "sim-b"]
    # Default lanes untouched
    assert set(tc.DEFAULT_LANES) == {"scoped", "full"}
    # Invalid configs fail loudly
    for bad in (
        {"lanes": {"x": {"slots": 0}}},
        {"lanes": {"x": {"slots": True}}},
        {"lanes": {"x": {"resources": []}}},
        {"lanes": {"x": {"resources": ["a", "a"]}}},
        {"lanes": {"x": {"slots": 3, "resources": ["a", "b"]}}},
    ):
        with pytest.raises(tc.ConfigError):
            tc.parse(bad)


def test_multi_slot_lane_bounds_concurrency(tmp_path):
    """AC-5: a 2-slot lane allows 2 concurrent holders with distinct PROCESS_LANE_SLOT
    values and refuses a 3rd with exit 75, restoring env vars on exit."""
    if os.name == "nt":
        pytest.skip("fcntl locks are Unix-only")
    lane_dir = tmp_path / "lanes"
    lane_dir.mkdir()
    cfg_path = tmp_path / "docs/process/testing.local.json"
    cfg_path.parent.mkdir(parents=True)
    cfg_path.write_text(json.dumps({
        "lanes": {
            "scoped": {"wait": 30},
            "full": {"wait": 30},
            "pool": {"wait": 0.4, "resources": ["res-0", "res-1"]},
        }
    }), encoding="utf-8")
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=tmp_path, check=True)
    env = {**os.environ, "PROCESS_LANE_DIR": str(lane_dir), "PYTHONDONTWRITEBYTECODE": "1"}
    env.pop("PROCESS_LANE_HELD", None)

    script = PROC / "lane.py"
    slot_file_1 = tmp_path / "s1"
    slot_file_2 = tmp_path / "s2"
    hold_cmd = (
        "import os, pathlib, sys, time; "
        "pathlib.Path(sys.argv[1]).write_text(os.environ['PROCESS_LANE_SLOT'] + ':' + os.environ['PROCESS_LANE_RESOURCE']); "
        "time.sleep(2.5)"
    )
    p1 = subprocess.Popen([sys.executable, str(script), "run", "--lane", "pool", "--",
                           sys.executable, "-c", hold_cmd, str(slot_file_1)],
                          cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    p2 = subprocess.Popen([sys.executable, str(script), "run", "--lane", "pool", "--",
                           sys.executable, "-c", hold_cmd, str(slot_file_2)],
                          cwd=tmp_path, env=env, stdout=subprocess.PIPE, stderr=subprocess.PIPE, text=True)
    try:
        for _ in range(40):
            if slot_file_1.exists() and slot_file_2.exists():
                break
            time.sleep(0.05)
        assert slot_file_1.exists() and slot_file_2.exists()
        got = {slot_file_1.read_text(), slot_file_2.read_text()}
        assert got == {"0:res-0", "1:res-1"}, got

        # 3rd concurrent caller must hit LaneBusy (exit 75)
        r3 = subprocess.run([sys.executable, str(script), "run", "--lane", "pool", "--wait", "0.3", "--",
                             sys.executable, "-c", "pass"],
                            cwd=tmp_path, env=env, capture_output=True, text=True)
        assert r3.returncode == 75, r3.stdout + r3.stderr
        assert "2/2 slots busy" in r3.stderr, r3.stderr
    finally:
        p1.wait(timeout=10)
        p2.wait(timeout=10)

    # After release, status shows free (2 slots)
    st = subprocess.run([sys.executable, str(script), "status"], cwd=tmp_path, env=env,
                        capture_output=True, text=True)
    assert st.returncode == 0
    assert "pool: free (2 slots)" in st.stdout, st.stdout


def test_sim_pool_reuses_fixed_slots(tmp_path, monkeypatch):
    """AC-6: sim_pool creates each slot simulator once, reuses it on subsequent runs,
    exports PROCESS_SIM_UDID/SIMULATOR_UDID, and prune never touches user-owned devices."""
    sp = _load("sim_pool")
    created: list[tuple[str, str, str]] = []
    deleted: list[str] = []
    devices: dict[str, list[dict]] = {
        "com.apple.CoreSimulator.SimRuntime.iOS-18-0": [
            {"name": "My Personal iPhone", "udid": "USER-UUID", "isAvailable": True},
            {"name": "Old Broken Sim", "udid": "UNAVAIL-UUID", "isAvailable": False},
            {"name": "dp-pool-iPhone-16-5", "udid": "EXCESS-UUID", "isAvailable": True},
        ]
    }

    def fake_simctl(*args, timeout=120.0):
        if args[:3] == ("list", "devices", "-j"):
            return subprocess.CompletedProcess(args, 0, json.dumps({"devices": devices}), "")
        if args[:3] == ("list", "runtimes", "-j"):
            return subprocess.CompletedProcess(
                args, 0, json.dumps({"runtimes": [
                    {"identifier": "com.apple.CoreSimulator.SimRuntime.iOS-18-0",
                     "name": "iOS 18.0", "version": "18.0", "isAvailable": True}
                ]}), "")
        if args[:3] == ("list", "devicetypes", "-j"):
            return subprocess.CompletedProcess(
                args, 0, json.dumps({"devicetypes": [
                    {"identifier": "com.apple.CoreSimulator.SimDeviceType.iPhone-16",
                     "name": "iPhone 16"}
                ]}), "")
        if args[:1] == ("create",):
            _, name, dt, rt = args
            udid = f"POOL-UUID-{len(created)}"
            created.append((name, dt, rt))
            devices[rt].append({"name": name, "udid": udid, "isAvailable": True})
            return subprocess.CompletedProcess(args, 0, udid + "\n", "")
        if args[:1] == ("delete",):
            deleted.append(args[1])
            return subprocess.CompletedProcess(args, 0, "", "")
        return subprocess.CompletedProcess(args, 0, "", "")

    monkeypatch.setattr(sp, "_simctl", fake_simctl)
    monkeypatch.setenv("PROCESS_LANE_DIR", str(tmp_path / "lanes"))
    monkeypatch.delenv("PROCESS_LANE_HELD", raising=False)

    # First run creates slot 0 simulator; second run reuses the exact same UDID (also with --runtime '18.0')
    out1 = tmp_path / "u1"
    out2 = tmp_path / "u2"
    out3 = tmp_path / "u3"
    code = "import os, pathlib, sys; pathlib.Path(sys.argv[1]).write_text(os.environ['PROCESS_SIM_UDID'])"
    rc1 = sp.main(["run", "--slots", "3", "--runtime", "18.0", "--reset", "none", "--", sys.executable, "-c", code, str(out1)])
    rc2 = sp.main(["run", "--slots", "3", "--runtime", "iOS 18.0", "--reset", "none", "--", sys.executable, "-c", code, str(out2)])
    assert rc1 == 0 and rc2 == 0
    assert out1.read_text() == out2.read_text() == "POOL-UUID-0"
    assert len(created) == 1  # created once, reused across version & name runtime specs!

    # --slots 1 must use slot 0 even when PROCESS_LANE_SLOT=2 is inherited from an outer env
    monkeypatch.setenv("PROCESS_LANE_SLOT", "2")
    rc3 = sp.main(["run", "--slots", "1", "--runtime", "18.0", "--reset", "none", "--", sys.executable, "-c", code, str(out3)])
    assert rc3 == 0 and out3.read_text() == "POOL-UUID-0" and len(created) == 1
    assert sp.main(["run", "--slots", "0", "--", sys.executable, "-c", "pass"]) == 2

    # Prune deletes unavailable and excess dp-pool-*-5, NEVER user-owned simulator
    rc_p = sp.main(["prune", "--slots", "3", "--apply"])
    assert rc_p == 0
    assert "unavailable" in deleted and "EXCESS-UUID" in deleted
    assert "USER-UUID" not in deleted
