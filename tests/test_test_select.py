"""test_select.py (#206): one selection rule for the hook, certify and a manual run."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"
SEL = PROC / "test_select.py"


def _git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, text=True, check=True).stdout.strip()


def _write(root, rel, text=""):
    p = root / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text)


BACKEND = {
    "paths": ["backend/"], "cwd": "backend",
    "runner": [sys.executable, "-c", "import sys, pathlib; pathlib.Path('ran-backend').write_text(' '.join(sys.argv[1:]))", "{paths}"],
    "full": [sys.executable, "-c", "import pathlib; pathlib.Path('ran-backend-full').write_text('x')"],
    "tests": ["backend/tests/**/test_*.py"],
    "map": [{"from": "backend/src/app/{pkg}/{sub}/**", "to": ["backend/tests/{pkg}/{sub}", "backend/tests/{pkg}"]},
            {"from": "backend/src/app/{pkg}/*.py", "to": ["backend/tests/{pkg}"]}],
    "pins": {"Makefile": ["backend/tests/audit/test_make.py"], "e2e/": ["backend/tests/audit/test_e2e.py"]},
    "unmapped": "skip",
}


@pytest.fixture
def repo(tmp_path):
    root = tmp_path / "r"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    _git(root, "config", "user.email", "t@t")
    _git(root, "config", "user.name", "t")
    _git(root, "config", "commit.gpgsign", "false")
    for rel in ("backend/src/app/api/users/views.py", "backend/src/app/api/util.py",
                "backend/src/app/core/db.py", "backend/tests/api/test_api.py",
                "backend/tests/audit/test_make.py", "backend/tests/audit/test_e2e.py",
                "backend/tests/_schema_template.py", "Makefile", "e2e/spec.ts", "README.md"):
        _write(root, rel, "x = 1\n")
    _write(root, "docs/process/testing.local.json", json.dumps({"stacks": {"backend": BACKEND}}))
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "base")
    _git(root, "checkout", "-q", "-b", "feature")
    return root


def _change(root, *rels, delete=()):
    for rel in rels:
        _write(root, rel, "x = 2\n")
    for rel in delete:
        _git(root, "rm", "-q", rel)
    _git(root, "add", "-A")
    _git(root, "commit", "-q", "-m", "change")


def _sel(root, *args, env=None):
    return subprocess.run([sys.executable, str(SEL), *args], cwd=root, capture_output=True, text=True,
                          env={**os.environ, "PYTHONDONTWRITEBYTECODE": "1", **(env or {})})


def _plan(root, *args):
    r = _sel(root, "plan", "--json", *args)
    assert r.returncode == 0, r.stderr
    return {s["name"]: s for s in json.loads(r.stdout)["stacks"]}


def _config(root, **backend):
    _write(root, "docs/process/testing.local.json", json.dumps({"stacks": {"backend": {**BACKEND, **backend}}}))
    _git(root, "commit", "-qam", "config")


def test_a_source_file_selects_its_closest_test_package_and_names_the_fallback(repo):
    _change(repo, "backend/src/app/api/users/views.py")
    s = _plan(repo)["backend"]
    assert s["action"] == "run" and s["targets"] == ["backend/tests/api"]
    assert any("no tests in backend/tests/api/users" in f for f in s["fallbacks"]), s


def test_a_helper_no_map_reaches_follows_the_unmapped_rule(repo):
    """Downstream: tests/_schema_template.py reached no map and a scoped certification ran everything."""
    _change(repo, "backend/tests/_schema_template.py")
    s = _plan(repo)["backend"]
    assert s["unmapped"] == ["backend/tests/_schema_template.py"] and s["action"] == "none", s
    _config(repo, unmapped="full")
    assert _plan(repo)["backend"]["action"] == "full"


def test_a_test_file_selects_itself_and_pins_fire_for_deleted_subjects(repo):
    _change(repo, "backend/tests/api/test_api.py", delete=["e2e/spec.ts"])
    s = _plan(repo)["backend"]
    assert s["targets"] == ["backend/tests/api/test_api.py", "backend/tests/audit/test_e2e.py"], s


def test_a_path_in_no_stack_counts_only_for_pins(repo):
    _change(repo, "README.md", "Makefile")
    s = _plan(repo)["backend"]
    assert s["targets"] == ["backend/tests/audit/test_make.py"] and not s["unmapped"], s


def test_a_branch_an_integration_ref_contains_changes_nothing(repo):
    s = _plan(repo)["backend"]
    assert s["action"] == "none" and not s["targets"]


def test_no_fork_point_is_no_answer(repo):
    _git(repo, "branch", "-D", "main")
    r = _sel(repo, "plan")
    assert r.returncode == 2 and "no fork point" in r.stderr, r.stderr


def test_a_local_selector_adds_targets_and_its_failure_is_no_empty_answer(repo):
    _write(repo, "sel.py", "import sys\nraw = sys.stdin.buffer.read().split(b'\\0')\n"
                          "assert b'backend/src/app/core/db.py' in raw\nprint('backend/tests/api')\n")
    _config(repo, select=[sys.executable, "sel.py"])
    _change(repo, "backend/src/app/core/db.py")
    s = _plan(repo)["backend"]
    assert s["targets"] == ["backend/tests/api"], s
    _write(repo, "sel.py", "import sys\nsys.exit(3)\n")
    _git(repo, "commit", "-qam", "broken selector")
    r = _sel(repo, "plan")
    assert r.returncode == 2 and "selector failed (3)" in r.stderr, r.stderr


def test_a_stack_that_selects_through_select_reports_no_skip(repo):
    """v2.94 (Kenni #2954): a source file no map entry reaches, in a stack with a `select`
    command, is the selector's to judge — never reported as "skipped here"."""
    _write(repo, "sel.py", "print('backend/tests/api')\n")
    _config(repo, select=[sys.executable, "sel.py"], map=[])
    _change(repo, "backend/src/app/core/db.py")
    r = _sel(repo, "run")
    assert r.returncode == 0, r.stderr
    out = r.stdout + r.stderr
    assert "skipped here" not in out, out
    assert "the stack's select command chose its targets" in out, out


def test_check_names_stale_pins_and_map_targets(repo):
    assert _sel(repo, "check").returncode == 0
    _config(repo, pins={"gone/": ["backend/tests/audit/test_missing.py"]},
            map=[{"from": "backend/src/{a}/**", "to": ["backend/nope/{a}"]}])
    r = _sel(repo, "check")
    assert r.returncode == 1
    assert "pin subject gone/" in r.stderr and "test_missing.py" in r.stderr and "map[0]" in r.stderr


def test_a_path_beginning_with_a_dash_reaches_the_runner_as_a_path(repo):
    _config(repo, tests=["backend/**/test_*.py"])
    _change(repo, "backend/-odd/test_x.py")
    r = _sel(repo, "run")
    assert r.returncode == 0, r.stderr
    assert (repo / "backend/ran-backend").read_text() == "./-odd/test_x.py"


def _lane_repo(repo, tmp_path):
    (repo / "scripts/process").mkdir(parents=True, exist_ok=True)
    for name in ("lane.py", "testing_config.py", "process_git.py"):
        shutil.copy(PROC / name, repo / "scripts/process" / name)
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "lane")
    return {"PROCESS_LANE_DIR": str(tmp_path / "lanes")}


def test_all_stacks_run_under_one_lane_hold(repo, tmp_path):
    env = _lane_repo(repo, tmp_path)
    # `started` names one hold: a hold per stack would write a new one (same pid or not)
    probe = ("import json, pathlib, sys; rec = json.loads(pathlib.Path(sys.argv[1]).read_text()); "
             "pathlib.Path(sys.argv[2]).write_text(f\"{rec['pid']} {rec['started']}\")")
    status = str(tmp_path / "lanes/test-lane-scoped.status")
    cfg = {"stacks": {
        "backend": {**BACKEND, "runner": [sys.executable, "-c", probe, status, str(tmp_path / "pid-a"), "{paths}"]},
        "web": {"paths": ["web/"], "cwd": ".", "tests": ["web/**/*.test.ts"], "unmapped": "skip",
                "runner": [sys.executable, "-c", probe, status, str(tmp_path / "pid-b"), "{paths}"]}}}
    _write(repo, "docs/process/testing.local.json", json.dumps(cfg))
    _change(repo, "backend/tests/api/test_api.py", "web/a.test.ts")
    r = _sel(repo, "run", env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (tmp_path / "pid-a").read_text() == (tmp_path / "pid-b").read_text()  # one holder for both


def test_a_busy_lane_runs_nothing_and_exits_75(repo, tmp_path):
    env = _lane_repo(repo, tmp_path)
    _write(repo, "docs/process/testing.local.json",
           json.dumps({"lanes": {"scoped": {"wait": 0.3}, "full": {"wait": 1}}, "stacks": {"backend": BACKEND}}))
    _change(repo, "backend/tests/api/test_api.py")
    holder = subprocess.Popen([sys.executable, str(repo / "scripts/process/lane.py"), "run", "--lane", "scoped",
                               "--", sys.executable, "-c", "import time; time.sleep(20)"],
                              cwd=repo, env={**os.environ, **env, "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        import time
        for _ in range(100):
            if (tmp_path / "lanes/test-lane-scoped.status").exists():
                break
            time.sleep(0.05)
        marker = tmp_path / "marker"
        marker.write_text("")
        r = _sel(repo, "run", env={**env, "PROCESS_SUITE_ABORT": str(marker)})
        assert r.returncode == 75 and "nothing ran" in r.stderr, r.stderr
        assert not (repo / "backend/ran-backend").exists()
        # #448: it gave up — one line naming its lane directory
        import urllib.parse
        named = urllib.parse.quote(str((tmp_path / "lanes").resolve()), safe="/")
        (line,) = marker.read_text().splitlines()
        assert line.startswith(f"lane-busy scoped dir={named} held by pid "), line
    finally:
        holder.kill()
        holder.wait()


def test_red_stops_and_a_runner_past_its_time_is_red_and_frees_the_lane(repo, tmp_path):
    env = _lane_repo(repo, tmp_path)
    _config(repo, runner=[sys.executable, "-c", "import time; time.sleep(5)", "{paths}"], timeout=0.5)
    _change(repo, "backend/tests/api/test_api.py")
    r = _sel(repo, "run", env=env)
    assert r.returncode == 1 and "did not finish in" in r.stdout and "red — backend" in r.stderr, r.stdout + r.stderr
    status = subprocess.run([sys.executable, "scripts/process/lane.py", "status"], cwd=repo, capture_output=True,
                            text=True, env={**os.environ, **env, "PYTHONDONTWRITEBYTECODE": "1"}).stdout
    assert "scoped: free" in status, status


def test_a_deleted_source_still_selects_the_tests_it_maps_to(repo):
    """Refute #206: the deleted module's test package ran nothing, even with unmapped=full."""
    _change(repo, delete=["backend/src/app/api/util.py"])
    s = _plan(repo)["backend"]
    assert s["action"] == "run" and s["targets"] == ["backend/tests/api"], s


def test_the_merge_class_asks_no_selector(repo):
    """A merge push runs its whole suite; a selector that fails cannot refuse it."""
    _write(repo, "sel.py", "import sys\nsys.exit(3)\n")
    _write(repo, "docs/process/testing.local.json", json.dumps(
        {"merge_suite": f"{sys.executable} -c \"open('ran-merge','w')\"",
         "stacks": {"backend": {**BACKEND, "select": [sys.executable, "sel.py"]}}}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "selector")
    r = _sel(repo, "run", "--class", "merge")
    assert r.returncode == 0 and (repo / "ran-merge").exists(), r.stdout + r.stderr


def test_certify_writes_after_green_on_a_clean_tree_and_the_next_run_reads_it(repo):
    _change(repo, "backend/tests/api/test_api.py")
    (repo / ".gitignore").write_text("backend/ran-*\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ignore output")
    r = _sel(repo, "run", "--certify")
    assert r.returncode == 0 and "push certificate written" in r.stdout, r.stdout + r.stderr
    (repo / "backend/ran-backend").unlink()
    r = _sel(repo, "run")
    assert "push certificate of tree" in r.stdout and not (repo / "backend/ran-backend").exists()


def test_certify_on_a_dirty_tree_tests_but_certifies_nothing(repo):
    _change(repo, "backend/tests/api/test_api.py")
    (repo / "stray.txt").write_text("x")
    r = _sel(repo, "run", "--certify")
    assert r.returncode == 0 and "no certificate will be written" in r.stdout, r.stdout


def test_the_merge_class_runs_the_merge_suite_without_a_certificate(repo):
    _write(repo, "docs/process/testing.local.json",
           json.dumps({"merge_suite": f"{sys.executable} -c \"open('ran-merge','w')\"", "stacks": {"backend": BACKEND}}))
    _git(repo, "commit", "-qam", "merge suite")
    r = _sel(repo, "run", "--class", "merge")
    assert r.returncode == 0 and (repo / "ran-merge").exists(), r.stdout + r.stderr


def test_the_merge_class_without_suite_or_full_is_refused(repo):
    _config(repo, full=None)
    r = _sel(repo, "run", "--class", "merge")
    assert r.returncode == 2 and "cannot be tested" in r.stderr, r.stderr


def test_no_configuration_selects_nothing(repo):
    _git(repo, "rm", "-q", "docs/process/testing.local.json")
    _git(repo, "commit", "-qm", "no config")
    r = _sel(repo, "run")
    assert r.returncode == 0 and "no test configuration" in r.stdout


# --- #209: the environment preflight -------------------------------------------------

def _preflight_cfg(repo, preflight, **more):
    _write(repo, "docs/process/testing.local.json",
           json.dumps({"preflight": preflight, **more, "stacks": {"backend": BACKEND}}))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "preflight")


@pytest.mark.parametrize("bad,more", [([], {}), ("make doctor", {}), ([""], {}), ({"run": ["x"]}, {}),
                                      (None, {"preflight_timeout": 5}),
                                      (["true"], {"preflight_timeout": float("nan")})],
                         ids=["empty", "string", "empty-arg", "object", "timeout-alone", "nan"])
def test_a_malformed_preflight_is_a_broken_configuration(repo, bad, more):
    _preflight_cfg(repo, bad, **more)
    r = _sel(repo, "plan")
    assert r.returncode == 2 and "preflight" in r.stderr, r.stderr


def test_a_red_preflight_runs_no_test_and_cannot_judge(repo):
    _preflight_cfg(repo, [sys.executable, "-c", "raise SystemExit(4)"])
    _change(repo, "backend/tests/api/test_api.py")
    r = _sel(repo, "run")
    assert r.returncode == 2 and "environment — the preflight exited 4; no test ran" in r.stderr, r.stderr
    assert not (repo / "backend/ran-backend").exists()


def test_a_green_preflight_runs_once_before_the_tests(repo):
    probe = "import pathlib; p = pathlib.Path('preflight.log'); p.write_text(p.read_text() + 'x' if p.exists() else 'x')"
    _preflight_cfg(repo, [sys.executable, "-c", probe])
    (repo / ".gitignore").write_text("preflight.log\nbackend/ran-*\n")
    _change(repo, "backend/tests/api/test_api.py", "backend/src/app/core/db.py")
    r = _sel(repo, "run")
    assert r.returncode == 0, r.stderr
    assert (repo / "preflight.log").read_text() == "x" and (repo / "backend/ran-backend").exists()


def test_a_preflight_past_its_time_cannot_judge(repo):
    _preflight_cfg(repo, [sys.executable, "-c", "import time; time.sleep(5)"], preflight_timeout=0.5)
    _change(repo, "backend/tests/api/test_api.py")
    r = _sel(repo, "run")
    assert r.returncode == 2 and "did not finish in 0.5 s" in r.stderr, r.stderr


def test_no_preflight_without_work_or_behind_a_certificate(repo):
    marker = "import pathlib; pathlib.Path('preflight.log').write_text('ran')"
    _preflight_cfg(repo, [sys.executable, "-c", marker])
    (repo / ".gitignore").write_text("preflight.log\nbackend/ran-*\n")
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "ignore")
    r = _sel(repo, "run")  # nothing changed on the branch: nothing to test
    assert r.returncode == 0 and not (repo / "preflight.log").exists(), r.stdout + r.stderr
    _change(repo, "backend/tests/api/test_api.py")
    assert _sel(repo, "run", "--certify").returncode == 0
    (repo / "preflight.log").unlink()
    r = _sel(repo, "run")  # the certificate covers the tree
    assert "push certificate of tree" in r.stdout and not (repo / "preflight.log").exists(), r.stdout


def test_a_red_preflight_certifies_nothing(repo):
    _preflight_cfg(repo, [sys.executable, "-c", "raise SystemExit(1)"])
    _change(repo, "backend/tests/api/test_api.py")
    assert _sel(repo, "run", "--certify").returncode == 2
    # same tree: a certificate would be read before the preflight runs again
    r = _sel(repo, "run")
    assert r.returncode == 2 and "certificate of tree" not in r.stdout, r.stdout


def test_a_preflight_that_cannot_start_is_the_environment_not_a_crash(repo):
    _preflight_cfg(repo, ["no-such-doctor-209"])
    _change(repo, "backend/tests/api/test_api.py")
    r = _sel(repo, "run")
    assert r.returncode == 2 and "the preflight cannot start" in r.stderr and "Traceback" not in r.stderr, r.stderr


def test_the_preflight_runs_once_for_all_stacks_and_inside_the_lane(repo, tmp_path):
    """Review #209: once per run, not per stack — and under the hold a busy lane refuses first."""
    env = _lane_repo(repo, tmp_path)
    status = tmp_path / "lanes/test-lane-scoped.status"
    probe = ("import pathlib, sys; held = pathlib.Path(sys.argv[1]).exists(); p = pathlib.Path('preflight.log'); "
             "p.write_text((p.read_text() if p.exists() else '') + ('held' if held else 'free') + '\\n')")
    cfg = {"preflight": [sys.executable, "-c", probe, str(status)], "stacks": {
        "backend": BACKEND,
        "web": {"paths": ["web/"], "cwd": ".", "tests": ["web/**/*.test.ts"], "unmapped": "skip",
                "runner": [sys.executable, "-c", "pass", "{paths}"]}}}
    _write(repo, "docs/process/testing.local.json", json.dumps(cfg))
    (repo / ".gitignore").write_text("preflight.log\nbackend/ran-*\n")
    _change(repo, "backend/tests/api/test_api.py", "web/a.test.ts")
    r = _sel(repo, "run", env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert (repo / "preflight.log").read_text() == "held\n"


def test_a_busy_lane_refuses_before_the_preflight_runs(repo, tmp_path):
    env = _lane_repo(repo, tmp_path)
    _preflight_cfg(repo, [sys.executable, "-c", "open('preflight.log', 'w')"],
                   lanes={"scoped": {"wait": 0.3}, "full": {"wait": 1}})
    _change(repo, "backend/tests/api/test_api.py")
    holder = subprocess.Popen([sys.executable, str(repo / "scripts/process/lane.py"), "run", "--lane", "scoped",
                               "--", sys.executable, "-c", "import time; time.sleep(20)"],
                              cwd=repo, env={**os.environ, **env, "PYTHONDONTWRITEBYTECODE": "1"})
    try:
        import time
        for _ in range(100):
            if (tmp_path / "lanes/test-lane-scoped.status").exists():
                break
            time.sleep(0.05)
        r = _sel(repo, "run", env=env)
        assert r.returncode == 75 and not (repo / "preflight.log").exists(), r.stderr
    finally:
        holder.kill()
        holder.wait()


def _testing_config():
    import importlib.util
    from pathlib import Path
    path = Path(__file__).resolve().parents[1] / "template/scripts/process/testing_config.py"
    # no bytecode next to the template: a render would carry the cache along
    before, sys.dont_write_bytecode = sys.dont_write_bytecode, True
    try:
        spec = importlib.util.spec_from_file_location("testing_config_areas", path)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.dont_write_bytecode = before
    return mod


@pytest.mark.parametrize("bad, says", [
    ({"areas": []}, "areas must be an object"),
    ({"areas": {"ui": "x/**"}}, "areas.ui must be a list of non-empty strings"),
    ({"areas": {"ui": ["x/**", ""]}}, "areas.ui must be a list of non-empty strings"),
    ({"areas": {"": ["x/**"]}}, "an area needs a name")])
def test_malformed_areas_are_a_broken_configuration(bad, says):
    tc = _testing_config()
    with pytest.raises(tc.ConfigError, match=says):
        tc.parse(bad)


def test_areas_parse_and_an_empty_area_is_valid():
    tc = _testing_config()
    assert tc.parse({"areas": {"ui": ["frontend/**"], "inert": []}})["areas"] == {
        "ui": ["frontend/**"], "inert": []}
    assert tc.parse({})["areas"] == {}


# --- #309: a non-finite wait or timeout disables the bound it configures -------------

_BOUNDS = [
    (lambda v: {"lanes": {"scoped": {"wait": v}}}, r"lanes\.scoped\.wait"),
    (lambda v: {"stacks": {"backend": {**BACKEND, "timeout": v}}}, r"stacks\.backend\.timeout")]


@pytest.mark.parametrize("value", [float("inf"), float("-inf"), float("nan")], ids=["inf", "-inf", "nan"])
@pytest.mark.parametrize("data, says", _BOUNDS, ids=["wait", "timeout"])
def test_a_non_finite_wait_or_timeout_is_a_broken_configuration(data, says, value):
    tc = _testing_config()
    with pytest.raises(tc.ConfigError, match=says):
        tc.parse(data(value))


@pytest.mark.parametrize("literal", ["Infinity", "-Infinity", "NaN"])
@pytest.mark.parametrize("data, says", _BOUNDS, ids=["wait", "timeout"])
def test_a_non_finite_json_literal_is_a_broken_configuration(tmp_path, data, says, literal):
    tc = _testing_config()
    # json.loads accepts these literals by default: the file is where they arrive
    _write(tmp_path, tc.CONFIG, json.dumps(data("<v>")).replace('"<v>"', literal))
    with pytest.raises(tc.ConfigError, match=says):
        tc.load(tmp_path)


# --- v2.88 (#378): red_ids — where the train reads pytest's own lastfailed ------------

def test_red_ids_parse_with_defaults():
    tc = _testing_config()
    assert tc.parse({})["red_ids"] == []
    got = tc.parse({"red_ids": [
        {"lastfailed": ".pytest_cache/v/cache/lastfailed"},
        {"lastfailed": "backend/.pytest_cache/v/cache/lastfailed", "rootdir": "backend/",
         "stage": "test-backend"}]})["red_ids"]
    assert got == [{"lastfailed": ".pytest_cache/v/cache/lastfailed", "rootdir": ".", "stage": None},
                   {"lastfailed": "backend/.pytest_cache/v/cache/lastfailed", "rootdir": "backend",
                    "stage": "test-backend"}]


@pytest.mark.parametrize("bad, says", [
    ({"red_ids": {"lastfailed": "x"}}, r"red_ids must be a list"),
    ({"red_ids": ["x"]}, r"red_ids\[0\] must be an object"),
    ({"red_ids": [{"rootdir": "."}]}, r"red_ids\[0\]\.lastfailed"),
    ({"red_ids": [{"lastfailed": ""}]}, r"red_ids\[0\]\.lastfailed"),
    ({"red_ids": [{"lastfailed": "/abs/lastfailed"}]}, r"red_ids\[0\]\.lastfailed"),
    ({"red_ids": [{"lastfailed": "../out/lastfailed"}]}, r"red_ids\[0\]\.lastfailed"),
    ({"red_ids": [{"lastfailed": "x", "rootdir": "a/../.."}]}, r"red_ids\[0\]\.rootdir"),
    ({"red_ids": [{"lastfailed": "x", "rootdir": 3}]}, r"red_ids\[0\]\.rootdir"),
    ({"red_ids": [{"lastfailed": "x", "stage": ""}]}, r"red_ids\[0\]\.stage"),
    ({"red_ids": [{"lastfailed": "x", "rootDir": "b"}]}, r"red_ids\[0\]: unknown key"),
    ({"red_ids": [{"lastfailed": "c/lastfailed"}, {"lastfailed": "./c//lastfailed", "stage": "b"}]},
     r"red_ids\[1\]\.lastfailed .*red_ids\[0\]")])
def test_a_malformed_red_ids_is_a_broken_configuration(bad, says):
    # DECISION 2026-11-04: a typo in the configuration is loud; a shared lastfailed
    # file would name the tests of the other stage
    tc = _testing_config()
    with pytest.raises(tc.ConfigError, match=says):
        tc.parse(bad)


# --- v2.119 T (#501): timeout_signatures — literal texts the train reads as a timeout ------

def test_timeout_signatures_parse_as_literal_texts():
    tc = _testing_config()
    assert "timeout_signatures" not in tc.parse({})  # absent: the v2.118 `proved` hash stays
    got = tc.parse({"timeout_signatures": ["Unable to find an element by", "("]})
    assert got["timeout_signatures"] == ["Unable to find an element by", "("]  # literal: "(" is fine


@pytest.mark.parametrize("bad", [
    "Unable to find", [""], [3], ["x"] * 21, ["x" * 201], [None],
])
def test_a_malformed_timeout_signatures_is_a_broken_configuration(bad):
    tc = _testing_config()
    with pytest.raises(tc.ConfigError, match=r"timeout_signatures must be"):
        tc.parse({"timeout_signatures": bad})


# --- v2.89 (#386): preboard — a check of seconds per candidate before it boards ------

def test_preboard_parses_with_its_timeout_and_defaults():
    tc = _testing_config()
    assert tc.parse({})["preboard"] is None and tc.parse({})["preboard_timeout"] == 120.0
    got = tc.parse({"preboard": ["make", "lint-fast"], "preboard_timeout": 30})
    assert got["preboard"] == ["make", "lint-fast"] and got["preboard_timeout"] == 30.0
    assert tc.parse({"preboard": ["true"]})["preboard_timeout"] == tc.DEFAULT_PREBOARD_TIMEOUT == 120.0


@pytest.mark.parametrize("bad, says", [
    ({"preboard_timeout": 5}, r"preboard_timeout without a preboard"),
    ({"preboard": ["true"], "preboard_timeout": 0}, r"preboard_timeout must be finite seconds > 0"),
    ({"preboard": ["true"], "preboard_timeout": float("inf")}, r"preboard_timeout must be finite seconds > 0"),
    ({"preboard": ["true"], "preboard_timeout": "30"}, r"preboard_timeout must be finite seconds > 0"),
    ({"preboard": ["true"], "preboard_timeout": True}, r"preboard_timeout must be finite seconds > 0"),
    ({"preboard": "make lint"}, r"preboard must be a non-empty list"),
    ({"preboard": []}, r"preboard must be a non-empty list")],
    ids=["without-preboard", "zero", "inf", "string", "bool", "shell-string", "empty"])
def test_a_malformed_preboard_is_a_broken_configuration(bad, says):
    # as with the preflight: a timeout without a command times nothing, a typo is loud
    tc = _testing_config()
    with pytest.raises(tc.ConfigError, match=says):
        tc.parse(bad)


# --- v2.105 P4.1: select + default unmapped=full bugfix & cert before merge preflight ---

def test_p41_select_with_default_unmapped_full_runs_selected_and_fails_closed_when_empty(repo):
    """P4.1 (r1 B5): a stack with `select` and default `unmapped='full'` runs the selector's
    targets (`action='run'`) when non-empty and still escalates fail-closed to `full` when
    the selector returns nothing."""
    _write(repo, "sel.py", "print('backend/tests/api')\n")
    _config(repo, select=[sys.executable, "sel.py"], map=[], unmapped="full")
    _change(repo, "backend/src/app/core/db.py")
    s = _plan(repo)["backend"]
    assert s["action"] == "run" and s["targets"] == ["backend/tests/api"], s
    assert s["unmapped"] == ["backend/src/app/core/db.py"]
    r = _sel(repo, "run")
    assert r.returncode == 0, r.stderr
    assert "the stack's select command chose its targets" in (r.stdout + r.stderr)

    # Empty selector output MUST still escalate fail-closed to `full`
    _write(repo, "sel.py", "pass\n")
    _git(repo, "commit", "-qam", "empty selector")
    s_empty = _plan(repo)["backend"]
    assert s_empty["action"] == "full" and s_empty["targets"] == [], s_empty


def test_p41_merge_certificate_skips_merge_stack_preflights(repo, tmp_path):
    """P4.1 (r1 M3): on a merge push with a valid local merge certificate, `test_select.run()`
    accepts the certificate before running merge-stack preflights."""
    marker = tmp_path / "preflight-ran"
    preflight_cmd = [sys.executable, "-c",
                     f"import pathlib; pathlib.Path({str(marker)!r}).write_text('ran')"]
    merge_suite = f"{sys.executable} -c pass"
    _write(repo, "docs/process/testing.local.json", json.dumps({
        "merge_suite": merge_suite,
        "stacks": {"backend": {**BACKEND, "preflight": preflight_cmd}},
    }))
    _git(repo, "commit", "-qam", "config merge_suite + preflight")
    _change(repo, "backend/src/app/api/util.py")
    # Write a valid local merge certificate for the current HEAD tree
    import importlib.util
    spec = importlib.util.spec_from_file_location("certificate", PROC / "certificate.py")
    cert = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(cert)
    tree = cert.evidence_tree(repo)
    ev = cert.merge_evidence(repo, merge_suite, None)
    ok, _ = cert.write(repo, "merge", ev, before_tree=tree, writer="train")
    assert ok

    r = _sel(repo, "run", "--class", "merge")
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no tests run" in (r.stdout + r.stderr), r.stdout + r.stderr
    assert not marker.exists(), "merge stack preflight should not run when merge cert already matches"


def test_timeout_kills_process_group(tmp_path):
    """P6.3: run_isolated kills the entire process group on timeout so grandchildren
    cannot survive or wedge communicate() by holding stdout open."""
    if os.name == "nt":
        pytest.skip("Unix process groups only")
    import importlib.util
    import time as _t
    spec = importlib.util.spec_from_file_location("process_git", PROC / "process_git.py")
    pg = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(pg)
    pid_file = tmp_path / "grandchild.pid"
    script = (
        f"import pathlib, subprocess, sys, time; "
        f"p = subprocess.Popen([sys.executable, '-c', 'import time; time.sleep(60)']); "
        f"pathlib.Path({str(pid_file)!r}).write_text(str(p.pid)); "
        f"time.sleep(60)"
    )
    with pytest.raises(subprocess.TimeoutExpired):
        pg.run_isolated([sys.executable, "-c", script], timeout=0.6, capture_output=True)
    # Grandchild must be dead promptly
    if pid_file.exists():
        gpid = int(pid_file.read_text().strip())
        for _ in range(20):
            try:
                os.kill(gpid, 0)
            except ProcessLookupError:
                break
            _t.sleep(0.1)
        else:
            pytest.fail(f"grandchild pid {gpid} survived run_isolated timeout")


def test_in_stack_prose_does_not_escalate_to_full(repo):
    """P8.1 (AC-8): prose docs (`frontend/README.md`, `frontend/docs/guide.md`) inside a stack
    with `unmapped='full'` do not escalate to `full` even when tracked tests exist under the
    stack root, while a fixture doc inside a test directory still triggers, and `scope` lists
    only touched stacks."""
    _write(repo, "frontend/tests/app.test.ts", "test('ok', () => {})\n")
    _write(repo, "docs/process/testing.local.json", json.dumps({
        "areas": {"inert": "default"},
        "stacks": {
            "backend": {**BACKEND, "unmapped": "full"},
            "frontend": {
                "paths": ["frontend/**"],
                "runner": [sys.executable, "-c", "pass", "{paths}"],
                "full": [sys.executable, "-c", "pass"],
                "tests": ["frontend/tests/*.test.ts"],
                "unmapped": "full",
                "exclude": ["frontend/storybook/**"],
            },
        },
    }))
    _git(repo, "add", "-A")
    _git(repo, "commit", "-qm", "config two stacks with tracked frontend test")
    _git(repo, "branch", "-f", "main", "HEAD")
    # Prose inside stack (root and docs subdir) + excluded storybook do NOT escalate to full
    _change(repo, "frontend/README.md", "frontend/docs/guide.md", "frontend/storybook/foo.ts")
    p = _plan(repo)
    assert p["frontend"]["action"] == "none" and p["backend"]["action"] == "none", p
    sc = _sel(repo, "scope")
    assert sc.returncode == 0 and sc.stdout.strip() == "", sc.stdout + sc.stderr

    # A doc living inside the test directory (fixture) still escalates
    _change(repo, "frontend/tests/fixtures/sample.md")
    p_fix = _plan(repo)
    assert p_fix["frontend"]["action"] == "full", p_fix

    # Real code inside backend -> scope reports only backend
    _git(repo, "reset", "-q", "--hard", "HEAD~2")
    _change(repo, "backend/src/app/api/orders.py")
    sc2 = _sel(repo, "scope")
    assert sc2.returncode == 0 and sc2.stdout.strip() == "backend", sc2.stdout + sc2.stderr






# --- v2.117 (#490): narrow red_ids entries and test_workers ----------------------

def test_legacy_stage_less_red_ids_entry_stays_unchanged():
    # the exact v2.88 form: no stage, rootdir defaulting to "." — measure-only, as before
    tc = _testing_config()
    got = tc.parse({"red_ids": [{"lastfailed": ".pytest_cache/v/cache/lastfailed"}]})["red_ids"]
    assert got == [{"lastfailed": ".pytest_cache/v/cache/lastfailed", "rootdir": ".", "stage": None}]


def test_narrow_red_ids_entries_parse():
    tc = _testing_config()
    cfg = tc.parse({
        "stacks": {"backend": BACKEND},
        "lanes": {"scoped": {}, "full": {}, "testlane": {}},
        "red_ids": [
            {"stage": "boundary", "narrow": True, "lane": "testlane"},
            {"stack": "backend", "narrow": True, "rootdir": "backend"},
            {"lastfailed": ".pytest_cache/v/cache/lastfailed", "stage": "boundary"},
        ]})
    stage, stack, legacy = cfg["red_ids"]
    assert stage == {"lastfailed": None, "rootdir": ".", "stage": "boundary", "stack": None,
                     "lane": "testlane", "narrow": True}
    assert stack["stack"] == "backend" and stack["narrow"] is True and stack["rootdir"] == "backend"
    assert legacy == {"lastfailed": ".pytest_cache/v/cache/lastfailed", "rootdir": ".", "stage": "boundary"}


@pytest.mark.parametrize("entry, says", [
    ({"stage": "a", "stack": "backend", "narrow": True}, r"stage or stack"),
    ({"narrow": True}, r"stage or stack"),
    ({"stage": "a", "narrow": False}, r"narrow"),
    ({"stage": "a", "narrow": "yes"}, r"narrow"),
    ({"stack": "backend", "lane": "scoped"}, r"narrow"),
    ({"stack": "nope", "narrow": True}, r"stack.*nope"),
    ({"stage": "a", "narrow": True, "lane": "nope"}, r"lane.*nope"),
    ({"stage": "../x", "narrow": True}, r"stage must be one name"),   # M5: the name lands in a path
    ({"stage": "a/b", "narrow": True}, r"stage must be one name"),
    ({"stage": "a", "junit": "j.xml", "narrow": True}, r"unknown key"),  # the dropped JUnit form
    ({"stage": "a", "retry": ["make", "a"], "narrow": True}, r"unknown key"),
    ({"lastfailed": "x", "stack": "backend"}, r"narrow"),
])
def test_a_malformed_narrow_red_ids_entry_is_refused(entry, says):
    tc = _testing_config()
    with pytest.raises(tc.ConfigError, match=says):
        tc.parse({"stacks": {"backend": BACKEND}, "red_ids": [entry]})


def test_a_unit_is_opted_in_once_and_a_lastfailed_path_belongs_to_one_entry():
    tc = _testing_config()
    with pytest.raises(tc.ConfigError, match=r"red_ids\[1\].*red_ids\[0\]"):
        tc.parse({"red_ids": [{"stage": "a", "narrow": True}, {"stage": "a", "narrow": True}]})
    with pytest.raises(tc.ConfigError, match=r"red_ids\[1\].*red_ids\[0\]"):
        tc.parse({"red_ids": [{"lastfailed": "r/x"}, {"stage": "a", "narrow": True, "lastfailed": "r/x"}]})


def test_test_workers_is_an_optional_positive_integer():
    tc = _testing_config()
    assert tc.parse({})["test_workers"] is None
    assert tc.parse({"test_workers": 6})["test_workers"] == 6
    for bad in (0, -1, 1.5, True, "6"):
        with pytest.raises(tc.ConfigError, match="test_workers"):
            tc.parse({"test_workers": bad})


def _sel_module():
    import importlib
    sys.path.insert(0, str(PROC))
    return importlib.import_module("test_select")


def test_push_evidence_carries_the_lane_suffix(tmp_path, monkeypatch):
    # A1 (#490): a remote lane's host is part of the push evidence, writer and reader alike
    s = _sel_module()
    cfg = {"stacks": [{"name": "backend"}]}
    assert s.push_evidence(cfg) == json.dumps(cfg["stacks"], sort_keys=True)  # no root: as before
    monkeypatch.setattr(s.certificate, "lane_suffix", lambda root: "\nlanes=t@vm:1")
    assert s.push_evidence(cfg, tmp_path).endswith("\nlanes=t@vm:1")
    monkeypatch.setattr(s.certificate, "lane_suffix", lambda root: None)
    assert s.push_evidence(cfg, tmp_path) is None


# --- v2.117 (#490): a red stack step heals through the one retry rule -------------------

_FLAKY_RUNNER = """
import os, sys
if os.environ.get("KILL"):
    os.kill(os.getpid(), 9)
os.execv(sys.executable, [sys.executable, "-m", "pytest", "-q", "-p", "no:cacheprovider", os.environ["UT"]])
"""
_FLAKY_TESTS = """
import os
from pathlib import Path
STATE = Path(os.environ["HEAL_STATE"])
def _once(name):
    p = STATE / name
    if p.exists():
        p.unlink()
        return True
    return False
def test_a(): pass
def test_b(): assert not _once("FLAKE"), "flaky"
def test_c(): assert not (STATE / "RED").exists(), "real defect"
""" + "".join(f"def test_m{i}(): assert not (STATE / 'MANY').exists()\n" for i in range(6))
_FLAKY_ID = "test_unit.py::test_b"


def _flaky_stack(repo, tmp_path, *, entry=True, state=("FLAKE",)):
    _write(repo, "backend/run.py", _FLAKY_RUNNER)
    stack = {**BACKEND, "runner": [sys.executable, "run.py", "{paths}"], "full": [sys.executable, "run.py"]}
    cfg = {"stacks": {"backend": stack}}
    if entry:
        cfg["red_ids"] = [{"stack": "backend", "narrow": True}]
    _write(repo, "docs/process/testing.local.json", json.dumps(cfg))
    _change(repo, "backend/tests/api/test_api.py")
    ut = tmp_path / "ut"
    ut.mkdir()
    (ut / "test_unit.py").write_text(_FLAKY_TESTS)
    heal = tmp_path / "heal-state"
    heal.mkdir()
    for name in state:
        (heal / name).write_text("x")
    return {"UT": str(ut / "test_unit.py"), "HEAL_STATE": str(heal), "PYTEST_ADDOPTS": "", "PYTHONPATH": "",
            "PYTEST_PLUGINS": ""}


def test_a_flaky_stack_step_heals_and_certifies_with_retried(repo, tmp_path):
    env = _flaky_stack(repo, tmp_path)
    r = _sel(repo, "run", "--certify", env=env)
    assert r.returncode == 0 and "push certificate written" in r.stdout, r.stdout + r.stderr
    assert "flaky — a defect" in r.stdout
    common = Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    (line,) = (common / "process-flakes.jsonl").read_text().splitlines()
    assert json.loads(line)["run"] == "test_select" and json.loads(line)["certify"] is True
    assert json.loads(line)["unit"] == "backend"
    rec = json.loads(next((common / "process-certificates/push").iterdir()).read_text())
    assert [i.rsplit("/", 1)[-1] for i in rec["retried"]] == [_FLAKY_ID] and rec["first_log"], rec


def test_the_hook_path_heals_without_certifying(repo, tmp_path):
    env = _flaky_stack(repo, tmp_path)
    r = _sel(repo, "run", env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    common = Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    assert json.loads((common / "process-flakes.jsonl").read_text())["certify"] is False


def test_a_stack_step_without_a_narrow_entry_stays_red(repo, tmp_path):
    env = _flaky_stack(repo, tmp_path, entry=False)
    r = _sel(repo, "run", env=env)
    assert r.returncode == 1 and "red — backend" in r.stderr, r.stdout + r.stderr
    assert "flakes:" not in r.stdout


def test_a_stack_step_failing_again_stays_red(repo, tmp_path):
    env = _flaky_stack(repo, tmp_path, state=("RED",))
    r = _sel(repo, "run", env=env)
    assert r.returncode == 1 and "failed again" in r.stdout, r.stdout + r.stderr


def test_a_stack_step_over_the_budget_stays_red(repo, tmp_path):
    env = _flaky_stack(repo, tmp_path, state=("MANY",))
    r = _sel(repo, "run", env=env)
    assert r.returncode == 1 and "over the budget" in r.stdout, r.stdout + r.stderr


def test_a_stack_step_killed_twice_for_memory_exits_75(repo, tmp_path):
    env = _flaky_stack(repo, tmp_path)
    r = _sel(repo, "run", env={**env, "KILL": "1"})
    assert r.returncode == 75 and "killed (memory)" in r.stderr, r.stdout + r.stderr


@pytest.mark.parametrize("second", ["red", "green"])
def test_the_ledger_is_written_only_once_every_step_is_green(repo, tmp_path, monkeypatch, second):
    # N-M2 ("records last"): step 1 heals, step 2 is red — no ledger line, no first-run log
    env = _flaky_stack(repo, tmp_path)
    for k, v in env.items():
        monkeypatch.setenv(k, v)
    monkeypatch.chdir(repo)
    s = _sel_module()
    cfg = {"red_ids": [{"stack": "backend", "narrow": True, "stage": None, "lane": None, "lastfailed": None,
                        "rootdir": "."}], "test_workers": None}
    tail = [sys.executable, "-c", "raise SystemExit(1)" if second == "red" else "pass"]
    work = [([sys.executable, "run.py"], "backend", 60.0, "backend full", "backend"),
            (tail, ".", 60.0, "other full", "other")]
    got = s._run_work(repo, cfg, work, klass="branch", certify=True, before=s.certificate.evidence_tree(repo))
    common = Path(_git(repo, "rev-parse", "--path-format=absolute", "--git-common-dir"))
    if second == "red":
        assert got == 1 and not (common / "process-flakes.jsonl").exists()
    else:
        assert got.state == "green" and len(got.retried) == 1 and got.first_log, got
        assert len((common / "process-flakes.jsonl").read_text().splitlines()) == 1


# --- v2.119 U (#498): the stress fixture key `ui_fixture` -----------------------------------

def test_ui_fixture_valid():
    tc = _testing_config()
    got = tc.parse({"ui_fixture": {"generator": ["uv", "run", "tools/f.py"], "min_longest": 48}})
    assert got["ui_fixture"] == {"generator": ["uv", "run", "tools/f.py"], "min_longest": 48,
                                 "min_entries": 20, "timeout": 300.0}
    got = tc.parse({"ui_fixture": {"generator": ["g"], "min_longest": 3, "min_entries": 5, "timeout": 9}})
    assert got["ui_fixture"]["min_entries"] == 5 and got["ui_fixture"]["timeout"] == 9.0
    for sep in ("—", "–", "-", ":"):
        got = tc.parse({"ui_fixture": f"none {sep} a settings page without lists"})
        assert got["ui_fixture"] == {"none": "a settings page without lists"}, sep
    assert "ui_fixture" not in tc.parse({})


@pytest.mark.parametrize("case, raw, says", [
    ("type", 5, "ui_fixture must be"),
    ("list", ["g"], "ui_fixture must be"),
    ("unknown_subkey", {"generator": ["g"], "min_longest": 3, "seed": 1}, "unknown key"),
    ("empty_argv", {"generator": [], "min_longest": 3}, "generator"),
    ("string_argv", {"generator": "uv run x", "min_longest": 3}, "generator"),
    ("min_longest_missing", {"generator": ["g"]}, "min_longest"),
    ("min_longest_zero", {"generator": ["g"], "min_longest": 0}, "min_longest"),
    ("min_longest_bool", {"generator": ["g"], "min_longest": True}, "min_longest"),
    ("min_longest_float", {"generator": ["g"], "min_longest": 4.0}, "min_longest"),
    ("min_entries_zero", {"generator": ["g"], "min_longest": 3, "min_entries": 0}, "min_entries"),
    ("min_entries_bool", {"generator": ["g"], "min_longest": 3, "min_entries": False}, "min_entries"),
    ("timeout_bool", {"generator": ["g"], "min_longest": 3, "timeout": True}, "timeout"),
    ("timeout_text", {"generator": ["g"], "min_longest": 3, "timeout": "60"}, "timeout"),
    ("timeout_inf", {"generator": ["g"], "min_longest": 3, "timeout": float("inf")}, "timeout"),
    ("timeout_zero", {"generator": ["g"], "min_longest": 3, "timeout": 0}, "timeout"),
    ("none_without_reason", "none", "reason"),
    ("none_placeholder_reason", "none — <reason>", "reason"),
    ("none_todo_reason", "none — TODO", "reason"),
    ("other_string", "maybe later", "none"),
])
def test_ui_fixture_rejects_case(case, raw, says):
    tc = _testing_config()
    with pytest.raises(tc.ConfigError, match=says):
        tc.parse({"ui_fixture": raw})


def test_ui_fixture_placeholder_parity():
    """testing_config stays stdlib-only, so it keeps its own copy of the placeholder rule."""
    import re
    tc = _testing_config()
    from _helpers import TEMPLATE_SCRIPTS
    src = (TEMPLATE_SCRIPTS / "check_review.py").read_text(encoding="utf-8")
    m = re.search(r'^PLACEHOLDER = (r".*")$', src, re.MULTILINE)
    assert m and tc._PLACEHOLDER == eval(m.group(1))  # noqa: S307 — a literal from our own source


def test_unknown_key_still_rejected():
    tc = _testing_config()
    with pytest.raises(tc.ConfigError, match="unknown key"):
        tc.parse({"ui_fixtures": {"generator": ["g"], "min_longest": 3}})
