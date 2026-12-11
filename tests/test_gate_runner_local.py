import json
import subprocess
import sys

import pytest


@pytest.mark.parametrize("armed", [False, True])
def test_form_strict_name_reserved(render_git, tmp_path, armed):
    """AC-6, R2-3: project configuration cannot replace the form gate."""
    root = render_git(tmp_path, {"project_name": "d", "modules": {}})
    scripts = root / "scripts/process"
    if armed:
        restored = subprocess.run([sys.executable, str(scripts / "gate_modes.py"),
                                   "restore", "form-strict", "--reason", "pilot"], cwd=root,
                                  capture_output=True, text=True)
        assert restored.returncode == 0, restored.stderr
    (root / "docs/process/gates.local.json").write_text(json.dumps({
        "form-strict": {"module": None, "command": ["scripts/process/form.py"]},
    }))
    result = subprocess.run([sys.executable, str(scripts / "gate_runner.py"), "--list"],
                            cwd=root, capture_output=True, text=True)
    assert result.returncode != 0 and "form-strict is reserved for the template" in result.stderr
