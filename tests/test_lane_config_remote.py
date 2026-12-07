"""v2.117 #488: the keys of a remote lane in `testing.local.json` (`testing_config._lanes`)."""
import importlib.util
import sys
from pathlib import Path

import pytest

PROC = Path(__file__).resolve().parents[1] / "template/scripts/process"


def _tc():
    sys.path.insert(0, str(PROC))
    try:
        spec = importlib.util.spec_from_file_location("testing_config_remote_t", PROC / "testing_config.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(PROC))
    return mod


def _lane(**spec):
    return {"lanes": {"full": {"wait": 60, **spec}}}


def test_remote_lane_keys_are_kept():
    tc = _tc()
    cfg = tc.parse(_lane(host="testlane", remote_root="/srv/lane", require=["command -v rg"],
                         tools=["uv --version"], match_local=["uname -r"], setup=["uv", "sync"],
                         env=["PROCESS_TEST_WORKERS"], artifacts=["coverage.xml"],
                         busy_window={"from": "02:30", "to": "05:00"}))
    full = cfg["lanes"]["full"]
    assert full["host"] == "testlane" and full["remote_root"] == "/srv/lane"
    assert full["require"] == ["command -v rg"] and full["tools"] == ["uv --version"]
    assert full["match_local"] == ["uname -r"] and full["setup"] == ["uv", "sync"]
    assert full["env"] == ["PROCESS_TEST_WORKERS"] and full["artifacts"] == ["coverage.xml"]
    assert full["busy_window"] == {"from": "02:30", "to": "05:00", "policy": "warn"}


def test_a_local_lane_is_unchanged():
    tc = _tc()
    assert tc.parse(_lane())["lanes"]["full"] == {"wait": 60.0, "nice": 0}


def test_lane_host_requires_remote_root():
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="remote_root"):
        tc.parse(_lane(host="testlane"))
    with pytest.raises(tc.ConfigError, match="host"):
        tc.parse(_lane(remote_root="/srv/lane"))


@pytest.mark.parametrize("host", ["-oProxyCommand=x", "a;b", "a b", "", "a$(x)"])
def test_lane_host_rejects_option_injection(host):
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="host"):
        tc.parse(_lane(host=host, remote_root="/srv/lane"))


@pytest.mark.parametrize("root", ["srv/lane", "/srv/la ne", "/srv/$(x)", "/srv/../etc", "//", "//tmp/foo",
                                  "/srv//lane", "/", "/.", "/srv/./lane"])
def test_lane_remote_root_must_be_a_plain_absolute_path(root):
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="remote_root"):
        tc.parse(_lane(host="h", remote_root=root))


@pytest.mark.parametrize("name", ["PROCESS_LANE_HERE", "PROCESS_LANE_DIR", "PROCESS_SUITE_ABORT",
                                  "PROCESS_LANE_HELD", "MAKEFLAGS", "GNUMAKEFLAGS", "1BAD", "A-B",
                                  "PROCESS_LANE_SLOT", "PROCESS_LANE_RESOURCE", "PROCESS_LANE_CLOCK"])
def test_lane_env_rejects_reserved_names(name):
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="env"):
        tc.parse(_lane(host="h", remote_root="/r", env=[name]))


@pytest.mark.parametrize("window", [{"from": "2:30", "to": "05:00"}, {"from": "02:30"},
                                    {"from": "02:30", "to": "25:00"},
                                    {"from": "02:30", "to": "05:00", "policy": "skip"}, "02:30-05:00"])
def test_busy_window_format(window):
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="busy_window"):
        tc.parse(_lane(host="h", remote_root="/r", busy_window=window))


def test_busy_window_defer_is_kept():
    tc = _tc()
    cfg = tc.parse(_lane(host="h", remote_root="/r",
                         busy_window={"from": "23:00", "to": "01:00", "policy": "defer"}))
    assert cfg["lanes"]["full"]["busy_window"]["policy"] == "defer"


@pytest.mark.parametrize("path", ["../x", "/abs", "", ".", "./", ".git", ".git/hooks", "sub/.git/x",
                                  ".GIT/hooks"])
def test_lane_artifact_path_rejects_dotdot_and_absolute(path):
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="artifacts"):
        tc.parse(_lane(host="h", remote_root="/r", artifacts=[path]))


@pytest.mark.parametrize("key", ["require", "tools", "match_local", "setup", "env", "artifacts", "busy_window",
                                 "runner", "host_env", "host_paths", "run_timeout", "scratch"])
def test_remote_keys_need_a_host(key):
    tc = _tc()
    value = ({"from": "01:00", "to": "02:00"} if key == "busy_window" else {"A": "b"} if key == "host_env"
             else 60 if key == "run_timeout" else ["/srv/x"] if key == "host_paths" else ["x"])
    with pytest.raises(tc.ConfigError, match="host"):
        tc.parse(_lane(**{key: value}))


# ---- v2.118 #497 (plan L, T1)

def _lane_mod():
    sys.path.insert(0, str(PROC))
    try:
        spec = importlib.util.spec_from_file_location("lane_cfg_t", PROC / "lane.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.remove(str(PROC))
    return mod


@pytest.mark.parametrize("runner", ["kenni-pidns", [], [""], [1], "x y"])
def test_runner_must_be_an_argv(runner):
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="runner"):
        tc.parse(_lane(host="h", remote_root="/r", runner=runner))


def test_runner_and_new_keys_are_kept():
    tc = _tc()
    full = tc.parse(_lane(host="h", remote_root="/r", runner=["kenni-pidns"], host_env={"PATH": "~/bin:/usr/bin"},
                          host_paths=["/srv/tools/"], run_timeout=2400, scratch=[".coverage"]))["lanes"]["full"]
    assert full["runner"] == ["kenni-pidns"] and full["host_env"] == {"PATH": "~/bin:/usr/bin"}
    assert full["host_paths"] == ["/srv/tools"] and full["run_timeout"] == 2400.0
    assert full["scratch"] == [".coverage"]


@pytest.mark.parametrize("env", [{"MAKEFLAGS": "n"}, {"PROCESS_LANE_HERE": "1"}, {"1A": "x"}, {"A": 1},
                                 {"PROCESS_LANE_OUT": "x"}, ["A"], {"MAKELEVEL": "1"}])
def test_host_env_rejects_reserved_and_make_names(env):
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="host_env"):
        tc.parse(_lane(host="h", remote_root="/r", host_env=env))


@pytest.mark.parametrize("paths", [["srv"], ["/"], ["/srv/../etc"], [""], "/srv", [1]])
def test_host_paths_must_be_absolute_prefixes(paths):
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="host_paths"):
        tc.parse(_lane(host="h", remote_root="/r", host_paths=paths))


@pytest.mark.parametrize("value", [0, -1, float("inf"), "60", True])
def test_run_timeout_must_be_positive(value):
    tc = _tc()
    with pytest.raises(tc.ConfigError, match="run_timeout"):
        tc.parse(_lane(host="h", remote_root="/r", run_timeout=value))


@pytest.mark.parametrize("name", ["PROCESS_LANE_OUT", "PROCESS_LANE_ROOT", "PROCESS_SUITE_DEADLINE"])
def test_out_and_deadline_names_are_reserved(name):
    tc = _tc()
    assert name in tc.RESERVED_ENV
    with pytest.raises(tc.ConfigError, match="env"):
        tc.parse(_lane(host="h", remote_root="/r", env=[name]))


def test_profile_names_runner_and_host_env():
    lane = _lane_mod()
    base = {"host": "h", "remote_root": "/r", "tools": ["uv --version"]}
    p0 = lane.profile(base)
    assert lane.profile({**base, "runner": ["kenni-pidns"]}) != p0
    with_env = lane.profile({**base, "host_env": {"KENNI_UV_PYTHON": "/usr/bin/python3.13"}})
    assert with_env != p0
    # B4: a changed value under the same name changes the profile
    assert lane.profile({**base, "host_env": {"KENNI_UV_PYTHON": "/usr/bin/python3.12"}}) != with_env


def test_v2117_cache_is_stale_after_the_contract_change():
    import hashlib
    import json
    lane = _lane_mod()
    spec = {"host": "h", "remote_root": "/r", "tools": ["uv --version"]}
    v2117 = hashlib.sha256(json.dumps({k: list(spec.get(k) or []) for k in ("require", "tools", "match_local",
                                                                             "setup")},
                                      sort_keys=True).encode()).hexdigest()
    assert lane.profile(spec) != v2117


@pytest.mark.parametrize("value,want", [(None, None), ("", None), ("abc", None), ("nan", None), ("inf", None),
                                        ("-inf", None), ("1700000000.5", 1700000000.5)])
def test_suite_deadline_parser_rejects_malformed_values(value, want):
    tc = _tc()
    environ = {} if value is None else {"PROCESS_SUITE_DEADLINE": value}
    assert tc.suite_deadline(environ) == want
    assert tc.suite_deadline_malformed(environ) is (value not in (None, "") and want is None)


def test_nested_deadline_keeps_the_earlier():
    tc = _tc()
    assert tc.export_suite_deadline({}, None) == {}
    assert tc.export_suite_deadline({}, 100, now=1000.0)["PROCESS_SUITE_DEADLINE"] == "1100.0"
    assert tc.export_suite_deadline({"PROCESS_SUITE_DEADLINE": "1050.0"}, 100, now=1000.0)[
        "PROCESS_SUITE_DEADLINE"] == "1050.0"
    assert tc.export_suite_deadline({"PROCESS_SUITE_DEADLINE": "9999.0"}, 100, now=1000.0)[
        "PROCESS_SUITE_DEADLINE"] == "1100.0"


def test_no_remote_lane_profile_or_suffix_change(tmp_path, monkeypatch):
    """A project without a remote lane: its lane keys parse as in v2.117 and the reuse
    suffix stays "" (no fingerprint, no `lanes=`)."""
    import json
    import subprocess
    tc, lane = _tc(), _lane_mod()
    subprocess.run(["git", "init", "-q", str(tmp_path)], check=True)
    (tmp_path / "docs/process").mkdir(parents=True)
    (tmp_path / "docs/process/testing.local.json").write_text(json.dumps({"lanes": {"scoped": {"wait": 30},
                                                                                     "full": {"wait": 3600}}}))
    monkeypatch.delenv("PROCESS_LANE_HERE", raising=False)
    assert lane.evidence_suffix(tmp_path) == ""
    parsed = tc.load(tmp_path)["lanes"]
    assert not any(k in spec for spec in parsed.values() for k in ("host_env", "runner", "host_paths",
                                                                    "run_timeout", "scratch"))


def _scoped_profile():
    return {
        "scoped_lane": "full",
        "lane_dir": "/tmp/shared-lanes",
        "lanes": {"scoped": {"wait": 0}, "full": {"host": "testlane", "remote_root": "/srv/lane",
                                                  "run_timeout": 60, "slots": 1}},
        "stacks": {"app": {"paths": ["app/"], "runner": ["run", "{paths}"], "unmapped": "skip"}},
    }


def test_scoped_lane_is_opt_in():
    tc = _tc()
    data = _scoped_profile()
    cfg = tc.parse(data)
    assert cfg.pop("scoped_lane") == "full"
    assert cfg["lanes"]["scoped"]["wait"] == 0.0
    data.pop("scoped_lane")
    assert cfg == tc.parse(data)


@pytest.mark.parametrize(("setting", "change"), [
    ("scoped_lane", lambda d: d.update(scoped_lane=None)),
    ("lane_dir", lambda d: d.update(lane_dir="relative")),
    ("lanes.full", lambda d: d["lanes"].update(full={})),
    ("run_timeout", lambda d: d["lanes"]["full"].pop("run_timeout")),
    ("slots", lambda d: d["lanes"]["full"].update(slots=2)),
    ("resources", lambda d: d["lanes"]["full"].update(resources=["one"])),
    ("env", lambda d: d["lanes"]["full"].update(env=["PROJECT_ENV"])),
    ("host_env", lambda d: d["lanes"]["full"].update(host_env={"PROJECT_ENV": "x"})),
    ("lanes.scoped", lambda d: d["lanes"].pop("scoped")),
    ("lanes.scoped", lambda d: d["lanes"].update(scoped=dict(d["lanes"]["full"]))),
    ("stacks", lambda d: d["stacks"].update(second=d["stacks"]["app"])),
    ("stacks", lambda d: d["stacks"].clear()),
    ("cwd", lambda d: d["stacks"]["app"].update(cwd="app")),
    ("select", lambda d: d["stacks"]["app"].update(select=["select"])),
    ("test_workers", lambda d: d.update(test_workers=2)),
])
def test_scoped_lane_names_unsupported_settings(setting, change):
    tc = _tc()
    data = _scoped_profile()
    change(data)
    with pytest.raises(tc.ConfigError) as error:
        tc.parse(data)
    assert setting in str(error.value)
    assert "remove" in str(error.value) and "scoped_lane" in str(error.value)
