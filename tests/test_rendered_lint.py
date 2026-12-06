import shutil
import subprocess

import pytest

# Module-gated scripts are named `{% ... %}name.py{% endif %}` or `name.py.jinja`,
# so the template repo's own `ruff check .` never lints their *source*. But
# copier renders them to real `.py` files in every consumer project — where the
# process's own lint gate then runs. This test renders the full template and
# lints the rendered Python, so a lint defect in a module-gated script (an unused
# import, dead variable, …) cannot ship invisibly again.

ALL_MODULES = {
    "speckit": True, "doc_drift_gate": True, "arch_onboarding": True,
    "feature_registry": True, "github_issues": True, "git_hooks": True,
    "sbom": True, "telemetry": True, "design_contracts": True,
    "sim_pool": True, "tower_ui": True, "optimization": True, "inventories": True,
    "live_preview": True,
}


@pytest.mark.skipif(shutil.which("ruff") is None, reason="ruff not on PATH")
def test_rendered_process_scripts_are_ruff_clean(render_ro):
    out = render_ro({"project_name": "demo", "modules": ALL_MODULES})
    scripts = out / "scripts" / "process"
    assert scripts.is_dir()
    py = sorted(str(p) for p in scripts.glob("*.py"))
    assert py, "no rendered process scripts to lint"
    r = subprocess.run(["ruff", "check", *py], capture_output=True, text=True)
    assert r.returncode == 0, f"ruff on rendered scripts:\n{r.stdout}\n{r.stderr}"


def test_rendered_process_scripts_are_valid_python(render_ro):
    # compile check even where ruff is absent: every rendered script must parse
    out = render_ro({"project_name": "demo", "modules": ALL_MODULES})
    scripts = sorted((out / "scripts" / "process").glob("*.py"))
    assert out / "scripts/process/live.py" in scripts, "live preview must render in the all-module check"
    assert out / "scripts/process/live_supervise.py" in scripts  # AC-27 red: file is absent
    for p in scripts:
        compile(p.read_text(encoding="utf-8"), str(p), "exec")
