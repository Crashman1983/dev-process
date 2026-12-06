"""The gitlink-only selection retained by L-P1 (#503)."""

import json

from _helpers import load_script, run_py
from test_pre_push import STACK, _env, _make_project, _write


def test_an_ignored_gitlink_bump_selects_its_owning_tests(render, tmp_path):
    """AC-16/17 as narrowed by L-P1: a gitlink-only range reaches the selector."""
    root, _, git = _make_project(render, tmp_path)
    old = git("rev-parse", "HEAD~1").stdout.strip()
    new = git("rev-parse", "HEAD").stdout.strip()
    path = "app/lib"
    _write(root, ".gitmodules", '[submodule "lib"]\n\tpath = app/lib\n'
                               '\turl = ./lib\n\tignore = all\n')
    stack = {**STACK, "map": [{"from": path, "to": ["app_tests"]}]}
    config = "docs/process/testing.local.json"
    _write(root, config, json.dumps({"stacks": {"app": stack}}))
    git("add", ".gitmodules", config)
    git("update-index", "--add", "--cacheinfo", f"160000,{old},{path}")
    git("commit", "-qm", "add submodule")
    base = git("rev-parse", "HEAD").stdout.strip()
    git("update-index", "--cacheinfo", f"160000,{new},{path}")
    git("commit", "-qm", "bump submodule")

    scripts = root / "scripts/process"
    review = load_script(scripts / "check_review.py")
    assert review.paths_in_flight(root, base=base) == {path}

    result = run_py(scripts / "test_select.py", "plan", "--base", base, "--json",
                    cwd=root, env=_env(tmp_path))
    assert result.returncode == 0, result.stderr
    selection = json.loads(result.stdout)
    assert selection["changed"] == [path]
    [step] = selection["stacks"]
    assert step["name"] == "app"
    assert step["action"] == "run"
    assert step["targets"] == ["app_tests"]
