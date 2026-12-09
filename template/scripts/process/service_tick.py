#!/usr/bin/env python3
"""Run the dispatch autopilot and, if configured, the train departure check."""

from __future__ import annotations

import argparse
import os
from pathlib import Path
import subprocess
import sys

sys.dont_write_bytecode = True
sys.path.insert(0, str(Path(__file__).resolve().parent))  # sibling imports

SCRIPTS = Path("scripts/process")


def _run(leg: str, root: Path, args: list[str], *, launch_failure: int) -> int:
    try:
        rc = subprocess.run(["uv", "run", *args], cwd=root, stdin=subprocess.DEVNULL).returncode
    except OSError as exc:
        print(f"service tick: {leg}: cannot start in {root}: {exc}", file=sys.stderr)
        return launch_failure
    if rc:
        status = 128 - rc if rc < 0 else rc
        detail = f" (signal {-rc})" if rc < 0 else ""
        print(f"service tick: {leg} exited {status}{detail} in {root}", file=sys.stderr)
        return status
    return 0


def _departure(controller: Path, configured: str) -> tuple[Path, Path]:
    # The controller's train module checks the location before any home code runs.
    import train

    if train._refuse_git_overrides():
        raise ValueError("inherited Git environment can redirect repository lookup")
    path = Path(configured)
    if not path.is_absolute():
        raise ValueError("PROCESS_TRAIN_HOME must be an absolute path")
    home = path.resolve(strict=True)
    top = train._git_bytes(home, "rev-parse", "--show-toplevel")
    if top is None or top.removesuffix(b"\n") != os.fsencode(home):
        raise ValueError("cannot verify the checkout root")
    common = train._git_directory(controller, "--git-common-dir")
    if common is None or train._git_directory(home, "--git-common-dir") != common:
        raise ValueError("cannot verify a common Git directory with the controller")
    if reason := train._train_location(home):
        raise ValueError(reason)
    script = (home / SCRIPTS / "train.py").resolve(strict=True)
    if not script.is_relative_to(home) or not script.is_file():
        raise ValueError("train.py must resolve to a regular file inside the checkout")
    return home, script


def main(argv: list[str]) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--root", default=".")
    parser.add_argument("--leg", choices=("autopilot", "depart", "both"), default="both")
    options = parser.parse_args(argv)
    controller = Path(options.root).resolve()
    dispatch = 0
    if options.leg != "depart":
        dispatch = _run("autopilot", controller, [
            str(controller / SCRIPTS / "dispatch.py"), "--root", str(controller), "autopilot", "--service-tick",
        ], launch_failure=1)
    if options.leg == "autopilot":
        return dispatch
    configured = os.environ.get("PROCESS_TRAIN_HOME")
    if configured is None:
        if options.leg == "depart":
            print("service tick: depart requires PROCESS_TRAIN_HOME", file=sys.stderr)
            return 2
        return dispatch
    try:
        home, script = _departure(controller, configured)
    except (Exception, SystemExit) as exc:
        print(f"service tick: depart refused for {configured!r}: {exc}", file=sys.stderr)
        depart = 2
    else:
        args = [str(script), "depart", "--root", str(home)]
        if options.leg == "depart":
            args.append("--allow-armed")
        depart = _run("depart", home, args, launch_failure=2)
    if dispatch not in (0, 75):
        return dispatch
    if depart not in (0, 75):
        return depart
    return dispatch or depart


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
