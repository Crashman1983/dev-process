"""Time the tower's build and the LAN view's freshness (v2.117, #473 AC-2).

uv run python tools/bench_tower_build.py                         # synthetic clone
uv run python tools/bench_tower_build.py --worktrees 10 --plans 500 --active 80 --watch 60
uv run python tools/bench_tower_build.py --root ~/src/kenni --watch 1800  # a real checkout, read-only

Synthetic: renders the template (this working tree) with the tower UI, then
builds a clone with `--plans` plan files on main (`--active` of them with open
tasks and a DECISION NEEDED) and `--worktrees` linked worktrees carrying them.
With `--root`, the given checkout is read as it is: nothing is written there
and no remote is fetched.

Prints JSON:
- `core_build_s`: `tower.build(slow=False)` — first run (cold caches) and the
  median of the warm runs, with the top cumulative functions of the cold run;
- `slow_sections_s`: `tower.slow_sections()` (lanes, local, Codex and source
  findings), the part the UI refreshes on its own clock;
- `views_s`: `build_ui_state` for both views from one table;
- `plan_parses`: entries in the plan-fact cache after the runs (one per
  unique plan text);
- with `--watch N`: the LAN view's displayed age (`age_seconds`) sampled once
  a second for N seconds while a viewer polls — p50, p95, max. The release
  needs p95 <= 15 s on the owner's host.

Times are the runner's; compare on one host, never against a fixed number.
"""
import argparse
import cProfile
import importlib.util
import io
import json
import os
import pstats
import shutil
import statistics
import subprocess
import sys
import tempfile
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
ENV = {**os.environ, "GIT_AUTHOR_NAME": "t", "GIT_AUTHOR_EMAIL": "t@t", "GIT_COMMITTER_NAME": "t",
       "GIT_COMMITTER_EMAIL": "t@t", "GIT_CONFIG_COUNT": "1", "GIT_CONFIG_KEY_0": "commit.gpgsign",
       "GIT_CONFIG_VALUE_0": "false"}


def render(work: Path) -> Path:
    import copier  # noqa: PLC0415 — only the synthetic run needs it

    snap = work / "source"
    snap.mkdir()
    shutil.copy2(ROOT / "copier.yml", snap / "copier.yml")
    shutil.copytree(ROOT / "template", snap / "template", ignore=shutil.ignore_patterns("__pycache__", "*.pyc"))
    project = work / "project"
    data = {"project_name": "bench", "harnesses": {"claude": True, "copilot": False, "agents_md": False},
            "modules": {"tower_ui": True}, "ci": {"github": True}}
    copier.run_copy(str(snap), str(project), data=data, defaults=True, unsafe=True, quiet=True)
    return project


def git(cwd: Path, *args: str) -> None:
    subprocess.run(["git", *args], cwd=cwd, env=ENV, check=True, capture_output=True)


def synthetic(work: Path, n_wt: int, n_plans: int, n_active: int) -> Path:
    project = render(work)
    plans = project / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    for i in range(n_plans):
        tasks = (f"- [x] done {i}\n- [ ] open {i}\n\nDECISION NEEDED 2026-12-01 worker: A or B for {i}?\n"
                 if i < n_active else "")
        (plans / f"2026-11-{1 + i % 28:02d}-plan-{i:04d}.md").write_text(
            f"# Plan {i}\nissue: #{1000 + i}\ntier: {2 + i % 2}\n\n## Aufgaben\n\n{tasks}", encoding="utf-8")
    git(project, "init", "-q", "-b", "main")
    git(project, "add", "-A")
    git(project, "commit", "-q", "-m", "base")
    bare = work / "origin.git"
    git(work, "clone", "-q", "--bare", str(project), str(bare))
    git(project, "remote", "add", "origin", str(bare))
    git(project, "fetch", "-q", "origin")
    for w in range(n_wt):
        git(project, "worktree", "add", "-q", "-b", f"feat/{1000 + w}-w", str(work / f"wt-{w}"), "main")
    return project


def load(project: Path):
    scripts = project / "scripts/process"
    sys.path.insert(0, str(scripts))
    sys.dont_write_bytecode = True
    spec = importlib.util.spec_from_file_location("tower_ui_bench", scripts / "tower_ui.py")
    ui = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(ui)
    return ui, ui._tower


def timed(fn):
    t0 = time.perf_counter()
    out = fn()
    return time.perf_counter() - t0, out


def profile_top(fn, n: int = 12) -> list[str]:
    prof = cProfile.Profile()
    prof.runcall(fn)
    buf = io.StringIO()
    pstats.Stats(prof, stream=buf).sort_stats("cumulative").print_stats(n)
    return [ln.rstrip() for ln in buf.getvalue().splitlines() if "{" not in ln and ln.strip()][-n:]


def watch(ui, root: Path, seconds: int) -> dict:
    srv, _tok = ui.create_server(root, host="127.0.0.1", port=0, read_only=True, cache_seconds=ui.DEFAULT_CACHE_SECONDS)
    ages: list[float] = []
    cold = time.monotonic()
    try:
        while srv.get_state() is None and time.monotonic() - cold < 600:
            time.sleep(0.2)
        first = time.monotonic() - cold
        end = time.monotonic() + seconds
        while time.monotonic() < end:
            snap = srv.get_state()  # a viewer's poll: schedules the next build when due
            if snap is not None:
                ages.append(float(snap["age_seconds"]))
            time.sleep(1.0)
    finally:
        srv.server_close()
    ages.sort()
    pick = (lambda q: ages[min(len(ages) - 1, int(q * len(ages)))]) if ages else (lambda q: None)
    return {"first_snapshot_s": round(first, 2), "samples": len(ages), "p50": pick(0.50), "p95": pick(0.95),
            "max": ages[-1] if ages else None, "budget_p95_s": 15}


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--root", type=Path, help="a real checkout, read as it is (no synthetic clone)")
    ap.add_argument("--worktrees", type=int, default=10)
    ap.add_argument("--plans", type=int, default=500)
    ap.add_argument("--active", type=int, default=80)
    ap.add_argument("--runs", type=int, default=3)
    ap.add_argument("--watch", type=int, default=0, help="seconds of freshness sampling (0: skip)")
    a = ap.parse_args()
    work = None if a.root else Path(tempfile.mkdtemp(prefix="bench-tower-"))
    try:
        root = a.root.resolve() if a.root else synthetic(work, a.worktrees, a.plans, a.active)
        ui, tower = load(root)
        stale, prompt = tower.resolve_stale_minutes(root), tower.resolve_prompt_minutes(root)

        def core():
            return tower.build(root, stale_minutes=stale, prompt_minutes=prompt, slow=False)
        top = profile_top(core)  # the cold run, under the profiler
        for c in (tower._PLAN_FACTS, tower._QUESTIONS, tower._WORK_IDS, tower._BLOBS):
            c.clear()
        cold_s, table = timed(core)
        warm = [timed(core)[0] for _ in range(a.runs)]
        slow_s, _slow = timed(lambda: tower.slow_sections(root, table))
        memo: dict = {}
        views_s, _v = timed(lambda: [ui.build_ui_state(root, redact_screen=r, table=table, memo=memo)
                                     for r in (False, True)])
        report = {
            "root": "synthetic" if work else str(root),
            "worktrees": len(table.get("worktrees") or []),
            "core_build_s": {"cold": round(cold_s, 3), "warm_median": round(statistics.median(warm), 3),
                             "cold_profile_top": top},
            "slow_sections_s": round(slow_s, 3),
            "views_s": round(views_s, 3),
            "plan_parses": len(tower._PLAN_FACTS),
        }
        if a.watch:
            report["freshness"] = watch(ui, root, a.watch)
        print(json.dumps(report, indent=2))
    finally:
        if work is not None:
            shutil.rmtree(work, ignore_errors=True)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
