"""#182: a gate killed by the runner's timeout says which phase was slow.

Downstream the review gate ran 936 s, was killed at 600 s and stood in the red
ledger as `review <day>`: indistinguishable from a review finding, and the
merge train held for hours on it."""
import datetime
import json
import shutil
import subprocess
import sys
from pathlib import Path
from urllib.parse import quote

import pytest

_SLOW_GATE = """import sys, time
def mark(name, kind):
    print(f"gate-phase: {name} {kind} {time.monotonic():.3f}", file=sys.stderr, flush=True)
mark("records", "start")
time.sleep(0.2)
mark("records", "done")
mark("stale_review", "start")
time.sleep(60)
"""


def _project(render, tmp_path: Path) -> Path:
    out = render(tmp_path / "p", {"project_name": "d", "modules": {}})
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    return out


def _run_with_timeout(out: Path, seconds: int, *args: str) -> subprocess.CompletedProcess[str]:
    """The rendered runner with a short GATE_TIMEOUT_S: the real 600 s is not a test."""
    runner = out / "scripts/process/gate_runner.py"
    code = ("import importlib.util, sys\n"
            "sys.dont_write_bytecode = True\n"
            f"spec = importlib.util.spec_from_file_location('gr', {str(runner)!r})\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            f"m.GATE_TIMEOUT_S = {seconds}\n"
            "sys.exit(m.main())\n")
    return subprocess.run([sys.executable, "-c", code, *args], cwd=out, capture_output=True, text=True)


_MARK_BUSY = (
    "import os\n"
    "from pathlib import Path\n"
    "marker = os.environ.get('PROCESS_SUITE_ABORT')\n"
    "if marker and Path(marker).is_file():\n"
    "    with open(marker, 'a', encoding='utf-8') as f:\n"
    "        f.write('lane-busy full held by another run\\n')\n"
)


def _gate(name: str, *argv: str) -> dict:
    return {name: {"module": None, "exec": list(argv)}}


@pytest.mark.parametrize("with_failure", [False, True])
@pytest.mark.parametrize("dispatch_verdict", [False, True])
def test_lane_busy_gate_under_make_aborts_with_red_gate_precedence(render, tmp_path, with_failure,
                                                                  dispatch_verdict):
    if not shutil.which("make"):
        pytest.skip("needs make")
    out = _project(render, tmp_path)
    (out / "busy.py").write_text(_MARK_BUSY + "raise SystemExit(75)\n", encoding="utf-8")
    (out / "Makefile").write_text(f'busy:\n\t"{sys.executable}" busy.py\n', encoding="utf-8")
    gates = _gate("busy", "make", "busy")
    if with_failure:
        gates.update(_gate("red", sys.executable, "-c", "raise SystemExit(2)"))
    (out / "docs/process/gates.local.json").write_text(json.dumps(gates), encoding="utf-8")

    args = ["--dispatch-verdict"] if dispatch_verdict else []
    r = _run_with_timeout(out, 10, "--jobs=2", *args)

    expected = (20 if with_failure else 22) if dispatch_verdict else (1 if with_failure else 75)
    assert r.returncode == expected, r.stdout + r.stderr
    assert "Error 75" in r.stderr
    assert "busy aborted: lane-busy full held by another run" in r.stderr
    red = (out / ".git/process-red-ledger").read_text(encoding="utf-8")
    assert "busy " not in red
    assert ("red " in red) == with_failure


@pytest.mark.parametrize("dispatch_verdict", [False, True])
def test_git_red_uses_its_own_dispatch_verdict(render, tmp_path, dispatch_verdict):
    """AC-B1: a failed runner-owned Git probe is judged red."""
    out = _project(render, tmp_path)
    (out / ".git/HEAD").write_text("broken\n")
    r = _run_with_timeout(out, 10, *(["--dispatch-verdict"] if dispatch_verdict else []))
    assert r.returncode == (21 if dispatch_verdict else 1), r.stdout + r.stderr
    assert "FAILED gates: git" in r.stdout


@pytest.mark.parametrize("status", [0, 3])
def test_child_verdict_text_on_either_stream_does_not_decide_runner_status(render, tmp_path, status):
    """AC-B1: only the bundled runner supplies a dispatch verdict."""
    out = _project(render, tmp_path)
    (out / "docs/process/gates.local.json").write_text(json.dumps(_gate(
        "probe", sys.executable, "-c",
        "import sys; print('ABORTED gates: child'); print('FAILED gates: git', file=sys.stderr); "
        f"raise SystemExit({status})",
    )))
    r = _run_with_timeout(out, 10, "--dispatch-verdict")
    assert r.returncode == (20 if status else 0), r.stdout + r.stderr
    assert "ABORTED gates: child" in r.stdout and "FAILED gates: git" in r.stderr


def test_a_gate_killed_after_a_lane_busy_marker_aborts(render, tmp_path):
    out = _project(render, tmp_path)
    (out / "busy.py").write_text(_MARK_BUSY + "import time\ntime.sleep(60)\n", encoding="utf-8")
    gates = _gate("busy", sys.executable, "busy.py")
    (out / "docs/process/gates.local.json").write_text(json.dumps(gates), encoding="utf-8")

    r = _run_with_timeout(out, 2)

    assert r.returncode == 75, r.stdout + r.stderr
    assert "was killed" in r.stderr and "lane-busy full" in r.stderr
    assert "FAILED gates:" not in r.stdout


@pytest.mark.parametrize("directory", ["foreign", "project", None])
def test_gate_counts_only_its_project_lane_busy_markers(render, tmp_path, monkeypatch, directory):
    out = _project(render, tmp_path)
    lanes = tmp_path / "project lanes"
    monkeypatch.setenv("PROCESS_LANE_DIR", str(lanes))
    named = {"foreign": tmp_path / "test lanes", "project": lanes}.get(directory)
    scope = f" dir={quote(str(named.resolve()), safe='/')}" if named is not None else ""
    script = _MARK_BUSY.replace("lane-busy full held", f"lane-busy full{scope} held")
    (out / "probe.py").write_text(script, encoding="utf-8")
    gates = _gate("probe", sys.executable, "probe.py")
    (out / "docs/process/gates.local.json").write_text(json.dumps(gates), encoding="utf-8")

    r = _run_with_timeout(out, 10)

    expected_abort = directory != "foreign"
    assert r.returncode == (75 if expected_abort else 0), r.stdout + r.stderr
    assert ("probe aborted: lane-busy full" in r.stderr) == expected_abort


def test_a_relative_lane_dir_counts_when_the_runner_starts_in_a_subdirectory(render, tmp_path, monkeypatch):
    """v2.121 integration review: the gate runs in the repo root, the runner may not; a
    relative PROCESS_LANE_DIR must name the same directory for the gate and the reader."""
    out = _project(render, tmp_path)
    (out / "sub").mkdir()
    monkeypatch.setenv("PROCESS_LANE_DIR", ".lanes")
    script = _MARK_BUSY.replace(
        "        f.write('lane-busy full held by another run\\n')\n",
        "        f.write(f\"lane-busy full dir={Path(os.environ['PROCESS_LANE_DIR']).resolve()} held\\n\")\n")
    assert "dir=" in script
    (out / "probe.py").write_text(script, encoding="utf-8")
    (out / "docs/process/gates.local.json").write_text(json.dumps(_gate("probe", sys.executable, "probe.py")),
                                                       encoding="utf-8")
    runner = out / "scripts/process/gate_runner.py"
    code = ("import importlib.util, sys\n"
            "sys.dont_write_bytecode = True\n"
            f"spec = importlib.util.spec_from_file_location('gr', {str(runner)!r})\n"
            "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
            "m.GATE_TIMEOUT_S = 10\n"
            "sys.exit(m.main())\n")
    r = subprocess.run([sys.executable, "-c", code], cwd=out / "sub", capture_output=True, text=True)
    assert r.returncode == 75, r.stdout + r.stderr


@pytest.mark.parametrize("route", ["remote", "local", "wait"])
def test_a_gate_lane_wait_gives_up_before_the_runner_kills_it(render, tmp_path, monkeypatch, route):
    fcntl = pytest.importorskip("fcntl")
    out = _project(render, tmp_path)
    lanes = tmp_path / "lanes"
    lanes.mkdir()
    monkeypatch.setenv("PROCESS_LANE_DIR", str(lanes))
    for key in ("PROCESS_LANE_HELD", "PROCESS_LANE_HERE", "PROCESS_SUITE_DEADLINE"):
        monkeypatch.delenv(key, raising=False)
    full = {"wait": 30}
    if route == "remote":
        full.update(host="unused", remote_root="/srv/lane")
    cfg = {"lanes": {"full": full}}
    (out / "docs/process/testing.local.json").write_text(json.dumps(cfg), encoding="utf-8")
    # Keep the real deadline calculation and queue, with a shorter lane reserve for the test.
    args = ["wait", "--lane", "full"] if route == "wait" else ["run", "--lane", "full", "--", "true"]
    launcher = ("import os, sys, time\nsys.path.insert(0, 'scripts/process')\n"
                "import lane\nlane.RESERVE_S = 0.25\n"
                f"rc = lane.main({args!r})\n"
                "assert time.time() < float(os.environ['PROCESS_SUITE_DEADLINE'])\n"
                "print(f'lane returned {rc}')\nraise SystemExit(rc)\n")
    (out / "queued.py").write_text(launcher, encoding="utf-8")
    gates = _gate("queued", sys.executable, "queued.py")
    (out / "docs/process/gates.local.json").write_text(json.dumps(gates), encoding="utf-8")

    with (lanes / "test-lane-full.lock").open("a+") as lock:
        fcntl.flock(lock, fcntl.LOCK_EX | fcntl.LOCK_NB)
        r = _run_with_timeout(out, 3)

    assert r.returncode == 75, r.stdout + r.stderr
    assert "lane returned 75" in r.stdout
    assert "queued aborted: lane-busy full" in r.stderr
    assert "was killed" not in r.stderr


def test_a_killed_gate_names_its_slow_phase_in_output_and_red_ledger(render, tmp_path):
    out = _project(render, tmp_path)
    (out / "scripts/slow_gate.py").write_text(_SLOW_GATE, encoding="utf-8")
    (out / "docs/process/gates.local.json").write_text(
        json.dumps({"slow": {"module": None, "command": ["scripts/slow_gate.py"]}}), encoding="utf-8")

    r = _run_with_timeout(out, 3)

    assert r.returncode == 1
    assert "killed during phase `stale_review`" in r.stderr, r.stderr
    assert "longest finished phase `records`" in r.stderr
    assert "the gate reached no verdict" in r.stdout  # the FAILED gates line
    today = datetime.date.today().isoformat()
    line = next(ln for ln in (out / ".git/process-red-ledger").read_text().splitlines()
                if ln.startswith("slow "))
    assert line.startswith(f"slow {today} exceeded 3s: killed during phase `stale_review`"), line


def test_the_red_ledger_still_reads_its_two_field_lines(render, tmp_path):
    out = _project(render, tmp_path)
    spec_code = ("import importlib.util, sys\nsys.dont_write_bytecode = True\n"
                 f"spec = importlib.util.spec_from_file_location('gr', {str(out / 'scripts/process/gate_runner.py')!r})\n"
                 "m = importlib.util.module_from_spec(spec); spec.loader.exec_module(m)\n"
                 "from pathlib import Path\n"
                 "p = Path(sys.argv[1])\n"
                 "p.write_text('review 2026-09-01\\nslow 2026-09-02 exceeded 600s: killed during phase `x`\\n')\n"
                 "print(m._read_red(p))\n")
    r = subprocess.run([sys.executable, "-c", spec_code, str(tmp_path / "ledger")],
                       capture_output=True, text=True)
    assert r.stdout.strip() == "{'review': '2026-09-01', 'slow': '2026-09-02'}", r.stdout + r.stderr


def test_phase_marks_stay_out_of_a_normal_run(render, tmp_path):
    out = _project(render, tmp_path)
    r = subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py")],
                       cwd=out, capture_output=True, text=True)
    assert "== running review ==" in r.stdout
    assert "gate-phase:" not in r.stdout + r.stderr
    direct = subprocess.run([sys.executable, str(out / "scripts/process/check_review.py"), "."],
                            cwd=out, capture_output=True, text=True)
    assert "gate-phase: records start" in direct.stderr  # the gate itself reports them


def test_tower_train_and_digest_show_the_reason_and_the_right_age(render, tmp_path):
    # the ledger has three readers besides the runner's own; a third field
    # must not turn the date into "red since <date> <reason>" with age 0
    out = _project(render, tmp_path)
    old = (datetime.date.today() - datetime.timedelta(days=5)).isoformat()
    (out / ".git/process-red-ledger").write_text(
        f"review {old} exceeded 600s: killed during phase `stale_review` (600 s in)\n", encoding="utf-8")
    tower = subprocess.run([sys.executable, str(out / "scripts/process/tower.py"), "--json"],
                           cwd=out, capture_output=True, text=True)
    gates = json.loads(tower.stdout)["gates"]
    assert gates == [{"gate": "review", "since": old, "age_days": 5,
                      "reason": "exceeded 600s: killed during phase `stale_review` (600 s in)"}], gates
    digest = subprocess.run([sys.executable, str(out / "scripts/process/human_digest.py")],
                            cwd=out, capture_output=True, text=True)
    assert f"**review** red since {old} (5 day(s)) (exceeded 600s: killed during phase `stale_review`" \
        in digest.stdout, digest.stdout + digest.stderr
