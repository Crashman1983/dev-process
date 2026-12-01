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


@pytest.mark.parametrize("key", ["require", "tools", "match_local", "setup", "env", "artifacts", "busy_window"])
def test_remote_keys_need_a_host(key):
    tc = _tc()
    value = {"from": "01:00", "to": "02:00"} if key == "busy_window" else ["x"]
    with pytest.raises(tc.ConfigError, match="host"):
        tc.parse(_lane(**{key: value}))
