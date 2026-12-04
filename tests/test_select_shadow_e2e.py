"""The first-test-folder miss is retained as a measurement (#378)."""
import json
import subprocess
import sys

import pytest

from test_select_shadow import _job, _store_rows
from test_select_shadow_policy import _commit_files, _git, testing_config, ts
from test_select_shadow_policy import repo as repo


@pytest.mark.parametrize("direct", [False, True], ids=["transitive", "with-direct-importer"])
def test_first_test_folder_of_an_untested_module_is_a_recorded_miss(repo, direct):
    _git(repo, "rm", "-rq", "tests/app")
    raw = {"merge_suite": "pytest -q", "stacks": {"py": {
        "paths": ["src/", "tests/"], "unmapped": "skip", "tests": ["tests/**/test_*.py"],
        "runner": [sys.executable, "-m", "pytest", "{paths}"],
        "full": [sys.executable, "-m", "pytest", "tests"],
        "map": [{"from": "src/{pkg}/**", "to": ["tests/{pkg}"]}],
    }}, "select_shadow": {"full_paths": [], "select_stacks": ["py"]}}
    _commit_files(repo, {
        testing_config.CONFIG: json.dumps(raw),
        "pytest.ini": "[pytest]\ntestpaths = tests\npython_files = test_*.py\npythonpath = .\n",
        "src/a/core.py": "from src.b import helpers\ndef f(): return helpers.g()\n",
        "src/b/helpers.py": "def g(): return 1\n",
        "tests/a/test_core.py": "from src.a.core import f\ndef test_f(): assert f() == 1\n",
    })
    if direct:
        _commit_files(repo, {
            "tests/a/test_direct.py": "from src.b.helpers import g\ndef test_direct(): assert g() == 1\n",
        })
    base = _git(repo, "rev-parse", "HEAD")
    _commit_files(repo, {
        "src/b/helpers.py": "def g(): return 2\n",
        "tests/b/test_helpers.py": "from src.b.helpers import g\ndef test_g(): assert g() == 2\n",
    })
    run = subprocess.run([sys.executable, "-m", "pytest", "-q", "tests"], cwd=repo,
                         capture_output=True, timeout=15)
    assert run.returncode == 1, run.stdout
    cache = repo / ".pytest_cache/v/cache/lastfailed"
    ids = sorted(json.loads(cache.read_text()))
    expected = ["tests/a/test_core.py::test_f"]
    if direct:
        expected.append("tests/a/test_direct.py::test_direct")
    assert ids == expected
    _job(repo, suite_ran=True, commit=_git(repo, "rev-parse", "HEAD"), base=base,
         cfg=testing_config.parse(raw), settings=testing_config.shadow_settings(raw),
         red_path="none-survived", red_tests={"stages": ["suite"],
         "sources": [{"stage": "suite", "rootdir": ".", "ids": ids}]})
    run = subprocess.run([sys.executable, ts.__file__, "shadow-compute", "--root", str(repo)],
                         capture_output=True, timeout=15)
    assert run.returncode == 0, run.stderr
    row, = _store_rows(repo)
    assert row["selection"] == "on"
    assert row["stacks"]["py"]["value"] == "targets"
    assert row["stacks"]["py"]["targets"] == (2 if direct else 1)
    assert row["red"]["known"] and row["red"]["n_narrowed"] == len(expected)
    assert row["missed_by_class"] == {"confirmed": 1}
    assert row["held"] == int(direct)
    assert row["missed"][0]["id"] == ids[0]
