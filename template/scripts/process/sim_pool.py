#!/usr/bin/env python3
"""macOS iOS Simulator pool: reuse a bounded set of named simulators across issues
instead of creating a fresh `xcrun simctl create` device per worktree/issue.

    sim_pool.py run [--slots N] [--device NAME] [--runtime ID] [--bundle-id ID]
                    [--reset terminate|uninstall|erase|none] [--wait SECONDS] -- CMD...
    sim_pool.py status [--slots N]
    sim_pool.py prune [--apply] [--slots N]

Backed by `lane.py`'s host-wide multi-slot `flock` pool (`ios-sim`, default 3 slots,
or configured under `lanes.ios-sim` in `docs/process/testing.local.json`). Never creates
or deletes user-owned simulators: only devices whose name starts with `dp-pool-` are
managed by the pool. Stdlib only.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import subprocess
import sys
from pathlib import Path

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))

import lane  # noqa: E402
import process_git  # noqa: E402

POOL_LANE = "ios-sim"
POOL_PREFIX = "dp-pool-"
DEFAULT_SLOTS = 3
DEFAULT_WAIT = 600.0
DEFAULT_DEVICE = "iPhone 16"


def _slug(text: str) -> str:
    return re.sub(r"[^A-Za-z0-9]+", "-", text.strip()).strip("-") or "iPhone"


def pool_device_name(device: str, slot: int) -> str:
    return f"{POOL_PREFIX}{_slug(device)}-{slot}"


def _simctl(*args: str, timeout: float = 120.0) -> subprocess.CompletedProcess:
    return subprocess.run(["xcrun", "simctl", *args], capture_output=True, text=True, timeout=timeout)


def list_devices() -> dict[str, list[dict]]:
    """runtime_id -> list of device dicts from `xcrun simctl list devices -j`."""
    r = _simctl("list", "devices", "-j")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"xcrun simctl list devices exited {r.returncode}")
    data = json.loads(r.stdout)
    devs = data.get("devices")
    return devs if isinstance(devs, dict) else {}


def list_runtimes() -> list[dict]:
    r = _simctl("list", "runtimes", "-j")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"xcrun simctl list runtimes exited {r.returncode}")
    data = json.loads(r.stdout)
    rts = data.get("runtimes")
    return rts if isinstance(rts, list) else []


def list_devicetypes() -> list[dict]:
    r = _simctl("list", "devicetypes", "-j")
    if r.returncode != 0:
        raise RuntimeError(r.stderr.strip() or f"xcrun simctl list devicetypes exited {r.returncode}")
    data = json.loads(r.stdout)
    dts = data.get("devicetypes")
    return dts if isinstance(dts, list) else []


def _resolve_runtime(requested: str | None) -> str:
    runtimes = [rt for rt in list_runtimes() if rt.get("isAvailable")]
    if requested:
        for rt in runtimes:
            if requested in (rt.get("identifier"), rt.get("name"), rt.get("version")):
                return str(rt["identifier"])
        raise RuntimeError(f"simulator runtime {requested!r} not found or unavailable")
    ios = [rt for rt in runtimes if "iOS" in str(rt.get("identifier", "")) or "iOS" in str(rt.get("name", ""))]
    if not ios:
        raise RuntimeError("no available iOS simulator runtime found")
    ios.sort(key=lambda rt: tuple(int(x) for x in re.findall(r"\d+", str(rt.get("version") or "0"))))
    return str(ios[-1]["identifier"])


def _resolve_devicetype(device: str) -> str:
    dts = list_devicetypes()
    for dt in dts:
        if device in (dt.get("identifier"), dt.get("name")):
            return str(dt["identifier"])
    low = device.lower()
    for dt in dts:
        if str(dt.get("name", "")).lower() == low:
            return str(dt["identifier"])
    # Fallback: newest iPhone device type if requested default is not installed on this Xcode
    iphones = [dt for dt in dts if "iPhone" in str(dt.get("name", ""))]
    if iphones:
        return str(iphones[-1]["identifier"])
    raise RuntimeError(f"simulator device type {device!r} not found")


def ensure_slot_device(slot: int, *, device: str = DEFAULT_DEVICE,
                       runtime: str | None = None) -> tuple[str, str, str]:
    """Return `(udid, name, runtime_id)` for `slot`, reusing an existing available
    `dp-pool-*` simulator or creating it once."""
    target_name = pool_device_name(device, slot)
    wanted_rt = _resolve_runtime(runtime) if runtime else None
    all_devs = list_devices()
    for rt_id, devs in all_devs.items():
        if wanted_rt is not None and rt_id != wanted_rt:
            continue
        for dev in devs:
            if dev.get("name") == target_name and dev.get("isAvailable", True):
                return str(dev["udid"]), target_name, rt_id
    rt_id = wanted_rt if wanted_rt is not None else _resolve_runtime(runtime)
    dt_id = _resolve_devicetype(device)
    r = _simctl("create", target_name, dt_id, rt_id)
    if r.returncode != 0 or not r.stdout.strip():
        raise RuntimeError(r.stderr.strip() or f"xcrun simctl create failed ({r.returncode})")
    return r.stdout.strip().splitlines()[-1].strip(), target_name, rt_id


def reset_device(udid: str, mode: str, bundle_id: str | None = None) -> None:
    if mode == "none":
        return
    if mode == "terminate" and bundle_id:
        _simctl("terminate", udid, bundle_id)
    elif mode == "uninstall" and bundle_id:
        _simctl("terminate", udid, bundle_id)
        _simctl("uninstall", udid, bundle_id)
    elif mode == "erase":
        _simctl("shutdown", udid)
        _simctl("erase", udid)


def pool_settings(slots: int | None = None, wait: float | None = None) -> dict:
    """Copy of `lane.config()` with `ios-sim` injected locally (never mutates DEFAULT_LANES)."""
    base = lane.config()
    lanes = {k: dict(v) for k, v in base["lanes"].items()}
    spec = dict(lanes.get(POOL_LANE, {"wait": DEFAULT_WAIT, "nice": 0, "slots": DEFAULT_SLOTS}))
    if slots is not None:
        if slots < 1:
            raise ValueError("--slots must be >= 1")
        spec["slots"] = slots
        spec.pop("resources", None)
    elif "slots" not in spec:
        spec["slots"] = DEFAULT_SLOTS
    if wait is not None:
        spec["wait"] = float(wait)
    lanes[POOL_LANE] = spec
    return {"dir": base["dir"], "lanes": lanes}


def summary(slots: int = DEFAULT_SLOTS) -> dict:
    """Inspect CoreSimulator devices: pool devices, extra pool slots beyond `slots`,
    non-pool available devices, and unavailable devices."""
    all_devs = list_devices()
    pool_devs: list[dict] = []
    unavailable: list[dict] = []
    other_available: list[dict] = []
    for rt_id, devs in all_devs.items():
        for dev in devs:
            entry = {**dev, "runtime": rt_id}
            if not dev.get("isAvailable", True):
                unavailable.append(entry)
            elif str(dev.get("name", "")).startswith(POOL_PREFIX):
                pool_devs.append(entry)
            else:
                other_available.append(entry)
    excess_pool: list[dict] = []
    for dev in pool_devs:
        m = re.search(r"-(\d+)$", str(dev.get("name", "")))
        if m and int(m.group(1)) >= slots:
            excess_pool.append(dev)
    return {
        "pool": pool_devs,
        "excess_pool": excess_pool,
        "unavailable": unavailable,
        "other_available": other_available,
    }


def cmd_run(args) -> int:
    cmd = args.cmd[1:] if args.cmd[:1] == ["--"] else args.cmd
    if not cmd:
        print("sim_pool: nothing to run (give the command after --)", file=sys.stderr)
        return 2
    try:
        settings = pool_settings(slots=args.slots, wait=args.wait)
    except ValueError as exc:
        print(f"sim_pool: {exc}", file=sys.stderr)
        return 2
    lane_spec = settings["lanes"][POOL_LANE]
    budget = lane_spec["wait"]
    multi = lane_spec.get("slots", 1) > 1 or bool(lane_spec.get("resources"))
    try:
        with lane.hold(POOL_LANE, wait=budget, label=args.label or " ".join(cmd)[:80], settings=settings):
            if multi:
                raw_slot = os.environ.get(lane.SLOT_ENV, "0").strip()
                try:
                    slot = int(raw_slot)
                except ValueError:
                    print(f"sim_pool: invalid {lane.SLOT_ENV}={raw_slot!r}", file=sys.stderr)
                    return 2
            else:
                slot = 0
            udid, name, _rt = ensure_slot_device(slot, device=args.device, runtime=args.runtime)
            reset_device(udid, args.reset, args.bundle_id)
            env = {
                **os.environ,
                "PROCESS_SIM_UDID": udid,
                "SIMULATOR_UDID": udid,
                "PROCESS_SIM_NAME": name,
            }
            print(f"sim_pool: slot {slot} → {name} ({udid})", file=sys.stderr, flush=True)
            try:
                proc = process_git.run_isolated(cmd, env=env)
                return proc.returncode
            finally:
                if args.reset in ("terminate", "uninstall") and args.bundle_id:
                    reset_device(udid, "terminate", args.bundle_id)
    except lane.LaneBusy as busy:
        lane.give_up(POOL_LANE, str(busy), settings=settings)
        print(lane.tempfail_message(busy, budget), file=sys.stderr)
        return lane.EX_TEMPFAIL
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"sim_pool: {exc}", file=sys.stderr)
        return 2


def cmd_status(args) -> int:
    settings = pool_settings(slots=args.slots)
    print(lane.describe(settings["dir"], POOL_LANE, settings))
    try:
        info = summary(slots=settings["lanes"][POOL_LANE]["slots"])
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"sim_pool: simctl unavailable ({exc})")
        return 0
    print(f"sim_pool: {len(info['pool'])} pool device(s), "
          f"{len(info['unavailable'])} unavailable, "
          f"{len(info['other_available'])} non-pool available")
    return 0


def cmd_prune(args) -> int:
    settings = pool_settings(slots=args.slots)
    slots = settings["lanes"][POOL_LANE]["slots"]
    try:
        info = summary(slots=slots)
    except (RuntimeError, OSError, subprocess.TimeoutExpired) as exc:
        print(f"sim_pool: simctl unavailable ({exc})", file=sys.stderr)
        return 2
    print(f"sim_pool: {len(info['unavailable'])} unavailable, "
          f"{len(info['excess_pool'])} excess pool device(s) (slot >= {slots})")
    if not args.apply:
        print("sim_pool: dry run — re-run with --apply to delete unavailable and excess pool devices")
        return 0
    rc = 0
    if info["unavailable"]:
        r = _simctl("delete", "unavailable")
        if r.returncode != 0:
            print(f"sim_pool: delete unavailable failed: {r.stderr.strip()}", file=sys.stderr)
            rc = 1
    for dev in info["excess_pool"]:
        r = _simctl("delete", str(dev["udid"]))
        if r.returncode != 0:
            print(f"sim_pool: delete {dev['name']} failed: {r.stderr.strip()}", file=sys.stderr)
            rc = 1
    return rc


def main(argv: list[str]) -> int:
    p = argparse.ArgumentParser(prog="sim_pool.py", description=(__doc__ or "").split("\n\n")[0])
    sub = p.add_subparsers(dest="command", required=True)
    run = sub.add_parser("run", help="acquire a pooled simulator slot and run CMD")
    run.add_argument("--slots", type=int, default=None)
    run.add_argument("--device", default=DEFAULT_DEVICE)
    run.add_argument("--runtime", default=None)
    run.add_argument("--bundle-id", default=None)
    run.add_argument("--reset", choices=("none", "terminate", "uninstall", "erase"), default="terminate")
    run.add_argument("--wait", type=float, default=None)
    run.add_argument("--label", default="")
    run.add_argument("cmd", nargs=argparse.REMAINDER)
    run.set_defaults(func=cmd_run)

    st = sub.add_parser("status", help="show simulator pool slot & device status")
    st.add_argument("--slots", type=int, default=None)
    st.set_defaults(func=cmd_status)

    pr = sub.add_parser("prune", help="delete unavailable and excess dp-pool-* simulators")
    pr.add_argument("--slots", type=int, default=None)
    pr.add_argument("--apply", action="store_true")
    pr.set_defaults(func=cmd_prune)

    args = p.parse_args(argv)
    return args.func(args)


if __name__ == "__main__":
    raise SystemExit(main(sys.argv[1:]))
