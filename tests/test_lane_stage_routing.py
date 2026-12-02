"""v2.118 #497 T7: per-stage routing end to end — a project shaped like Kenni's merge suite
(markers, a reader map under `$HOME`, a coverage store, a retry target) whose heavy stage
commands run through `lane.py run --lane full --out …` on the fake host of
`test_lane_remote`. State the suite keeps stays local; only `--out` travels back."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

from test_lane_remote import HEAL_DRIVER, Rig, _flaky_tests, _summary

pytestmark = pytest.mark.skipif(not sys.platform.startswith("linux"), reason="the fake host needs /proc")

MAKEFILE = """\
PY := {py}
LANE := $(PY) scripts/process/lane.py run --lane full

test-merge: merge-precheck front boundary

merge-precheck:
\tmkdir -p .merge && git rev-parse HEAD^{{tree}} > .merge/start-tree

front:
\techo "STAGE_BEGIN front" > .merge/front.marker
\t$(LANE) --out out/front -- sh stages/front.sh; rc=$$?; [ $$rc = 0 ] && $(PY) stages/post_front.py; \\
\techo "STAGE_END front $$rc" >> .merge/front.marker; exit $$rc

boundary:
\techo "STAGE_BEGIN boundary" > .merge/boundary.marker
\t$(LANE) --out out/boundary -- sh stages/boundary.sh; rc=$$?; [ $$rc = 0 ] && $(PY) stages/post_boundary.py; \\
\techo "STAGE_END boundary $$rc" >> .merge/boundary.marker; exit $$rc

test-merge-retry:
\t$(PY) stages/retry.py
"""

FRONT = """\
printf '{"tests": ["%s/tests/test_a.py::test_x"], "trace": 1}\\n' "$PROCESS_LANE_ROOT" > "$PROCESS_LANE_OUT/front.json"
"""

# red once when the host holds `red-once`: a counter in the host's $HOME
BOUNDARY = """\
c="$HOME/boundary-count"; n=$(cat "$c" 2>/dev/null || echo 0); echo $((n + 1)) > "$c"
printf '{"covered": 3}\\n' > "$PROCESS_LANE_OUT/cov.json"
if [ -f "$HOME/red-once" ] && [ "$n" = 0 ]; then exit 1; fi
"""

POST_FRONT = """\
import json, os
from pathlib import Path
meta = json.loads(Path("out/front/.lane.json").read_text())
names = json.loads(Path("out/front/front.json").read_text())["tests"]
rel = [n.removeprefix(meta["root"] + "/") for n in names]
store = Path(os.environ["HOME"]) / "reader-map.json"
store.write_text(json.dumps({"tests": rel}))
"""

POST_BOUNDARY = """\
import json, os
from pathlib import Path
if os.environ.get("PROCESS_HEAL_NARROW") != "1":
    tree = Path(".merge/start-tree").read_text().strip()
    store = Path(os.environ["HOME"]) / "cov-store"
    store.mkdir(exist_ok=True)
    (store / f"{tree}.json").write_text(Path("out/boundary/cov.json").read_text())
"""

RETRY = """\
import subprocess, sys
from pathlib import Path
rc = 0
for marker in sorted(Path(".merge").glob("*.marker")):
    end = [ln.split() for ln in marker.read_text().splitlines() if ln.startswith("STAGE_END")]
    if end and end[-1][2] != "0":
        rc = subprocess.run(["make", marker.stem]).returncode or rc
sys.exit(rc)
"""


def _routed(tmp_path: Path, **lane) -> tuple[Rig, Path]:
    rig = Rig(tmp_path, lane={"artifacts": ["out"], **lane},
              cfg={"merge_suite": "make -k test-merge"}, ignore="out/\n.merge/\n")
    stages = rig.proj / "stages"
    stages.mkdir()
    (rig.proj / "Makefile").write_text(MAKEFILE.format(py=sys.executable))
    for name, text in (("front.sh", FRONT), ("boundary.sh", BOUNDARY), ("post_front.py", POST_FRONT),
                       ("post_boundary.py", POST_BOUNDARY), ("retry.py", RETRY)):
        (stages / name).write_text(text)
    rig.commit("routed suite")
    home = tmp_path / "local-home"
    home.mkdir()
    return rig, home


def _make(rig: Rig, home: Path, *targets: str, **extra) -> subprocess.CompletedProcess:
    return subprocess.run(["make", "-k", *targets], cwd=rig.proj, env=rig.env(HOME=str(home), **extra),
                          capture_output=True, text=True, timeout=300)


def _end(rig: Rig, stage: str) -> str:
    return (rig.proj / ".merge" / f"{stage}.marker").read_text().split()[-1]


def test_per_stage_suite_keeps_markers_map_and_coverage_local(tmp_path):
    rig, home = _routed(tmp_path)
    r = _make(rig, home, "test-merge")
    assert r.returncode == 0, r.stdout + r.stderr
    assert _end(rig, "front") == "0" and _end(rig, "boundary") == "0"
    assert json.loads((home / "reader-map.json").read_text()) == {"tests": ["tests/test_a.py::test_x"]}
    tree = (rig.proj / ".merge/start-tree").read_text().strip()
    assert json.loads((home / "cov-store" / f"{tree}.json").read_text()) == {"covered": 3}
    sys.path.insert(0, str(rig.proj / "scripts/process"))
    try:
        import certificate  # noqa: PLC0415
        evidence = certificate.run_evidence(rig.proj, "make -k test-merge", None)
        assert evidence and "\nlanes=full@" in evidence, evidence
        before = certificate.evidence_tree(rig.proj)
        ok, why = certificate.write(rig.proj, "merge", evidence, before_tree=before, writer="test")
        assert ok, why
        assert certificate.find(rig.proj, ("merge",), {"merge": evidence}) is not None
    finally:
        sys.path.remove(str(rig.proj / "scripts/process"))
        sys.modules.pop("certificate", None)


def test_merge_retry_reruns_only_the_red_stage_remote(tmp_path):
    rig, home = _routed(tmp_path)
    (rig.home / "red-once").write_text("")
    r = _make(rig, home, "test-merge")
    assert r.returncode != 0 and _end(rig, "front") == "0" and _end(rig, "boundary") == "1", r.stdout + r.stderr
    runs_before = len(_summary(r.stderr))
    retry = _make(rig, home, "test-merge-retry")
    assert retry.returncode == 0, retry.stdout + retry.stderr
    assert _end(rig, "boundary") == "0" and _end(rig, "front") == "0"
    assert len(_summary(retry.stderr)) == 1 and runs_before == 2  # only boundary went to the host again
    assert (rig.home / "boundary-count").read_text().strip() == "2"


def test_deadline_in_the_first_stage_aborts_the_suite_not_red(tmp_path):
    rig, home = _routed(tmp_path, run_timeout=3)
    (rig.proj / "stages/front.sh").write_text("sleep 60\n")
    rig.commit("slow front")
    driver = subprocess.run([sys.executable, "-c", HEAL_DRIVER], cwd=rig.proj, env=rig.env(HOME=str(home)),
                            capture_output=True, text=True, timeout=300)
    out = json.loads(driver.stdout.strip().splitlines()[-1])
    assert out["state"] not in ("green", "red") and not out["ok"], (out, driver.stderr[-3000:])
    assert "deadline" in driver.stderr, driver.stderr[-3000:]


COV_PLUGIN = """\
import json, os
def pytest_addoption(parser):
    parser.addoption("--cov-report", action="append", default=[])
def pytest_unconfigure(config):  # not a hook that can change the exit (the heal refuses those)
    for spec in config.getoption("--cov-report"):
        kind, _, path = spec.partition(":")
        if kind == "json" and path:
            open(path, "w").write(json.dumps({"narrow": os.environ.get("PROCESS_HEAL_NARROW")}))
"""

NARROW_SUITE = """\
import os, subprocess, sys, time
from pathlib import Path
gd = Path(subprocess.run(["git", "rev-parse", "--absolute-git-dir"], capture_output=True, text=True).stdout.strip())
(gd / "merge-suite").mkdir(exist_ok=True)
(gd / "merge-suite" / "stages").write_text("unit\\n")
start = time.time()
pytest = f"{sys.executable} -m pytest -q -p no:cacheprovider tu --cov-report=json:$PROCESS_LANE_OUT/c.json"
code = subprocess.run([sys.executable, "scripts/process/lane.py", "run", "--lane", "full", "--out", "out/unit",
                       "--", "sh", "-c", pytest], env={**os.environ, "PROCESS_HEAL_STAGE": "unit"}).returncode
(gd / "merge-suite" / "unit.time").write_text(f"{start} {time.time()} {code}\\n")
if code == 0 and os.environ.get("PROCESS_HEAL_NARROW") != "1":  # the coverage store: full runs only
    store = Path(os.environ["HOME"]) / "cov-store"
    store.mkdir(exist_ok=True)
    (store / "unit.json").write_text(Path("out/unit/c.json").read_text())
sys.exit(code)
"""


def test_narrowed_heal_of_a_routed_stage_end_to_end(tmp_path):
    """B5: the narrowed stage writes `--cov-report=json:$PROCESS_LANE_OUT/c.json` (an
    absolute path in the run's clone) under the allowlist, a `runner` and `--out`: the
    heal key matches across runs, the stage heals, and no coverage comes from the
    narrowed run."""
    rig = Rig(tmp_path, lane={"artifacts": ["out"], "runner": ["env"],
                              "host_paths": [os.path.dirname(sys.executable)]},
              cfg={"merge_suite": f"{sys.executable} suite.py",
                   "red_ids": [{"stage": "unit", "narrow": True, "lane": "full"}]},
              ignore="out/\n.pytest_cache/\n__pycache__/\n")
    import shutil  # noqa: PLC0415
    from test_lane_remote import PROC  # noqa: PLC0415
    shutil.copytree(PROC / "heal_plugin", rig.proj / "scripts/process/heal_plugin",
                    ignore=shutil.ignore_patterns("__pycache__"))
    (rig.proj / "suite.py").write_text(NARROW_SUITE)
    (rig.proj / "conftest.py").write_text(COV_PLUGIN)
    (rig.proj / "tu").mkdir()
    (rig.proj / "tu/test_tu.py").write_text(_flaky_tests([tmp_path / "FLAKE-0"]))
    rig.commit("suite")
    assert rig.doctor().returncode == 0
    home = tmp_path / "local-home"
    home.mkdir()
    r = subprocess.run([sys.executable, "-c", HEAL_DRIVER], cwd=rig.proj, env=rig.env(HOME=str(home)),
                       capture_output=True, text=True, timeout=300)
    out = json.loads(r.stdout.strip().splitlines()[-1])
    assert out["state"] == "green" and out["retried"] == ["tu/test_tu.py::test_flaky_0"], (out, r.stderr[-3000:])
    assert out["ok"], out
    assert not (home / "cov-store").exists()  # the first run was red, the re-run narrowed
    assert json.loads((rig.proj / "out/unit/c.json").read_text()) == {"narrow": "1"}
    assert (rig.proj / "out/unit/.lane.json").is_file()
