"""The register reads the rendered template against real, pinned Git objects."""
import ast
import hashlib
import json
import os
import shutil
import subprocess
import sys

import pytest

from conftest import _BASE_DEFAULTS
from test_speckit import _probe_repo

ARCHIVE = ".process-work/plans/archive"
REVIEWS = ".process-work/reviews"
RISK = "## Residuals\n- R1 [data] Check `src/data.py`\n"
BASE = f"{ARCHIVE}/base.md"
CLOSER = f"{ARCHIVE}/followup.md"


def git(root, *args):
    return subprocess.run(["git", *args], cwd=root, capture_output=True, check=True).stdout


def write(root, rel, content):
    path = root / rel
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_bytes(content if isinstance(content, bytes) else content.encode())


def commit(root):
    git(root, "add", "-A")
    git(root, "commit", "-qm", "records")


@pytest.fixture
def repo(render, tmp_path):
    out = render(tmp_path, {"project_name": "risk"})
    assert not (out / "scripts/process/check_issues.py").exists()
    git(out, "init", "-qb", "main")
    git(out, "config", "user.email", "t@t")
    git(out, "config", "user.name", "t")
    commit(out)
    return out


def cli(root, *args, env=None, cwd=None):
    result = subprocess.run([sys.executable, str(root / "scripts/process/risks.py"), *args],
                            cwd=cwd or root, text=True, capture_output=True, env=env)
    assert result.returncode == 0, result.stderr
    return result


def listing(root, *args, env=None):
    return json.loads(cli(root, "list", "--json", *args, env=env).stdout)


def h(text):
    return hashlib.sha1(text.encode()).hexdigest()[:8]


def test_each_source_yields_one_risk_with_its_id(repo):
    write(repo, f"{ARCHIVE}/größe.md", """\ufeff# Plan
### ReSiDuAl exposure
- **R-1:** [Data] export waits
  #### Follow-up
  for `./src/export.py:2-4`
- A   legacy item with `pkg/`
  and `plain.py::test_case`
### Other
- R9 unrelated
REFUTE work=größe round=2: 2 scenarios, 1 finding — residual R2: [production] stale `src/c.py`; held R3
- **DoD-deviation:** open AC-3 of #51 — [security] validate `src/d.py`
DoD-deviation: **continues** #51 — [data] never a risk
DoD-deviation: _continues_ #51 — [data] also excluded
""")
    write(repo, f"{REVIEWS}/report.md", """- **FINDING sev=minor action=accept at=src/two%20words.py:2-3 user_id=1 [SECURITY]
FINDING sev=minor action=accept class=Foo leaks [data]
FINDING sev=minor action=fix ignored
""")
    write(repo, f"{REVIEWS}/evidence/ignored.md", "FINDING action=accept")
    commit(repo)
    rows = {r["id"]: (r["tags"], r["paths"]) for r in listing(repo)["risks"]}
    assert rows == {
        "größe:R-1": (["data"], ["src/export.py"]),
        "größe:h" + h("A legacy item with `pkg/` and `plain.py::test_case`"): ([], ["pkg/", "plain.py"]),
        "größe:r2-R2": (["production"], ["src/c.py"]),
        "größe:dod-" + h("open AC-3 of #51 — [security] validate `src/d.py`"): (["security"], ["src/d.py"]),
        "report:f-" + h("user_id=1 [SECURITY] src/two%20words.py:2-3"): (["security"], ["src/two words.py"]),
        "report:f-" + h("class=Foo leaks [data]"): (["data"], []),
    }
    assert len(listing(repo, "--files", "other/export.py")["risks"]) == 0
    assert [r["id"] for r in listing(repo, "--files", "export.py")["risks"]] == ["größe:R-1"]
    assert len(listing(repo, "--files", "pkg/child.py", "other/plain.py")["risks"]) == 1


def test_a_merged_close_closes(repo):
    write(repo, BASE, RISK)
    write(repo, CLOSER, "- **Closes-risk:** BASE:r1 — removed the exposure\n")
    commit(repo)
    assert listing(repo)["risks"] == []
    assert listing(repo)["unmatched_closes"] == []


def test_duplicate_bold_labels_merge_metadata_and_remain_one_close_target(repo):
    write(repo, BASE, RISK.replace("R1 [data]", "**R1 — Existing style** [data]")
          + "- __R1__: [security] Check `src/access.py`\n")
    commit(repo)
    rows = listing(repo)["risks"]
    assert len(rows) == 1 and rows[0]["id"] == "base:R1"
    assert rows[0]["tags"] == ["data", "security"]
    assert rows[0]["paths"] == ["src/access.py", "src/data.py"]
    write(repo, CLOSER, "Closes-risk: BASE:r1\n")
    commit(repo)
    assert listing(repo)["risks"] == []


def test_closes_that_must_not_close(repo):
    write(repo, BASE, RISK + "Closes-risk: base:R1, unknown:R9\n")
    write(repo, f"{ARCHIVE}/other.md", RISK)
    write(repo, "specs/other/plan.md", RISK.replace("src/data.py", "src/copy.py"))
    write(repo, CLOSER, "Closes-risk: other:R1\nCloses-risk: malformed\n")
    write(repo, f"{REVIEWS}/report.md", "Closes-risk: base:R1, report:R1\n")
    write(repo, ".process-work/plans/2020-01-01-active.md", "Closes-risk: base:R1, active:R1\n")
    commit(repo)
    write(repo, CLOSER, "Closes-risk: base:R1\n")
    listed = listing(repo)
    assert {r["source"] for r in listed["risks"]} == {BASE, f"{ARCHIVE}/other.md", "specs/other/plan.md"}
    assert len(listed["unmatched_closes"]) == 4
    for reason in ("self", "unknown", "ambiguous", "malformed"):
        assert reason in str(listed["unmatched_closes"])
    # A report declaration is a retention marker, even though it cannot close a risk.
    code = ("from pathlib import Path; import risks; "
            "assert '.process-work/reviews/report.md' in risks.collect(Path.cwd()).protected_sources()")
    result = subprocess.run([sys.executable, "-c", code], cwd=repo, capture_output=True, text=True,
                            env={**os.environ, "PYTHONPATH": str(repo / "scripts/process")})
    assert result.returncode == 0, result.stderr


def test_fenced_and_commented_markers_are_quotation(repo):
    write(repo, BASE, """## Residuals
- R1 Real
```md
- R2 Fenced
DoD-deviation: quoted
```
<!--
- R3 Hidden
Closes-risk: base:R1
-->
""")
    write(repo, f"{REVIEWS}/report.md", "<!-- FINDING action=accept -->\n")
    commit(repo)
    assert [r["id"] for r in listing(repo)["risks"]] == ["base:R1"]


def test_comment_continuation_does_not_open_a_residual_heading(repo):
    write(repo, BASE, """# Plan
Prose with an inline comment <!--
--> ## Residuals
- R1 Outside the residual section

## Residuals
- R2 Inside the residual section
""")
    commit(repo)
    data = listing(repo)
    assert data["status"] == "complete"
    assert [r["id"] for r in data["risks"]] == ["base:R2"]


@pytest.mark.parametrize("candidate", ["./", ""])
def test_empty_file_filter_cannot_match_a_directory(repo, candidate):
    write(repo, BASE, RISK.replace("src/data.py", "pkg/"))
    commit(repo)
    assert listing(repo, "--files", candidate)["risks"] == []
    assert listing(repo, "--files", candidate, "./pkg/child.py")["open"] == 1


@pytest.mark.parametrize("location", ["./", "./:10"])
def test_finding_without_a_normalized_path_has_no_file_match(repo, location):
    write(repo, f"{REVIEWS}/report.md", f"FINDING sev=minor action=accept at={location} Inspect\n")
    commit(repo)
    data = listing(repo)
    assert data["open"] == 1 and data["risks"][0]["paths"] == []
    assert listing(repo, "--files", "pkg/")["risks"] == []


@pytest.mark.parametrize("var", ["GIT_GLOB_PATHSPECS", "GIT_NOGLOB_PATHSPECS", "GIT_ICASE_PATHSPECS"])
def test_register_ignores_inherited_git_pathspec_modes(repo, var):
    write(repo, BASE, RISK)
    commit(repo)
    data = listing(repo, env={**os.environ, var: "1"})
    assert data["status"] == "complete"
    assert [r["id"] for r in data["risks"]] == ["base:R1"]


def test_human_list_spaces_risk_ids_and_tags(repo):
    write(repo, BASE, RISK + "- R2 Legacy risk\n")
    commit(repo)
    lines = cli(repo, "list").stdout.splitlines()
    assert f"- base:R1 [data] ({BASE}): R1 [data] Check `src/data.py` — files: src/data.py" in lines
    assert f"- base:R2 ({BASE}): R2 Legacy risk" in lines


def test_untagged_entries_are_unclassified(repo):
    write(repo, BASE, "## Residuals\n- R1 private legacy text\n\nDoD-deviation:\n")
    commit(repo)
    result = cli(repo, "deploy", "--ref", "HEAD").stdout
    assert "2 unclassified" in result
    assert "no tagged risks in the scanned base records" in result
    assert "private legacy text" not in result


@pytest.mark.parametrize("fault", ["risk", "closer", "encoding", "ambiguity", "symlink", "directory",
                                    "ref", "listing", "timeout", "finding", "empty"])
def test_partial_read_is_never_a_total(repo, fault):
    if fault != "empty":
        write(repo, BASE, RISK)
        write(repo, CLOSER, "Closes-risk: base:R1\n")
    if fault == "encoding":
        write(repo, f"{ARCHIVE}/other.md", b"\xff")
    elif fault == "ambiguity":
        write(repo, f"{ARCHIVE}/other.md", "<!-- unclosed\n")
    elif fault == "symlink":
        (repo / ARCHIVE / "bad.md").symlink_to("base.md")
    elif fault == "directory":
        write(repo, f"{ARCHIVE}/bad.md/nested.txt", "a directory")
    elif fault == "finding":
        write(repo, f"{REVIEWS}/fault.md", "FINDING sev=major at=:0 action=accept title\n")
    if fault != "empty":
        commit(repo)
    if fault in ("risk", "closer"):
        oid = git(repo, "rev-parse", "HEAD:" + (BASE if fault == "risk" else CLOSER)).decode().strip()
        (repo / ".git/objects" / oid[:2] / oid[2:]).unlink()
    if fault == "ref":
        git(repo, "branch", "-m", "unrecognized")
    env = None
    if fault == "listing":
        env = fake_git(repo, 'if [ "$2" = ls-tree ]; then exit 1; fi')
    if fault == "timeout":
        # Inject a timeout in the rendered program without waiting for the real deadline.
        code = ("import json, risks, subprocess; "
                "subprocess.run = lambda *a, **k: (_ for _ in ()).throw(subprocess.TimeoutExpired(a, 10)); "
                "print(json.dumps(risks.list_result(risks.collect(risks.Path.cwd()))))")
        timed_out = subprocess.run([sys.executable, "-c", code], cwd=repo, text=True, capture_output=True,
                                   env={**os.environ, "PYTHONPATH": str(repo / "scripts/process")})
        assert timed_out.returncode == 0, timed_out.stderr
        data = json.loads(timed_out.stdout)
    else:
        data = listing(repo, env=env)
    if fault == "empty":
        assert data["status"] == "complete" and data["risks"] == [] and data["open"] == 0
    else:
        assert data["status"] == "unknown" and data["error"]
        assert data["risks"] is None and data["open"] is None
        assert not data["unmatched_closes"]
        if fault != "timeout":
            result = cli(repo, "deploy", env=env)
            assert "open total unknown" in result.stdout and result.stderr
            assert "unclassified" not in result.stdout


def fake_git(repo, body):
    import shlex
    real = shlex.quote(shutil.which("git"))
    folder = repo.parent / "shim"
    folder.mkdir(exist_ok=True)
    wrapper = folder / "git"
    wrapper.write_text(f'#!/bin/sh\n{body}\nexec {real} "$@"\n')
    wrapper.chmod(0o755)
    return {**os.environ, "PATH": f"{folder}:{os.environ['PATH']}"}


def test_default_snapshot_only_falls_back_on_absence(repo):
    main = git(repo, "rev-parse", "main").decode().strip()
    git(repo, "symbolic-ref", "refs/remotes/site/HEAD", "refs/remotes/site/release")
    assert listing(repo)["ref"] == main
    env = fake_git(repo, 'if [ "$2" = for-each-ref ]; then exit 1; fi')
    assert listing(repo, env=env)["status"] == "unknown"
    env = fake_git(repo, 'if [ "$2" = for-each-ref ]; then echo "warning: broken ref" >&2; fi')
    assert listing(repo, env=env)["status"] == "unknown"

    git(repo, "checkout", "-qb", "release")
    write(repo, BASE, RISK)
    commit(repo)
    release = git(repo, "rev-parse", "HEAD").decode().strip()
    git(repo, "update-ref", "refs/remotes/site/release", release)
    assert listing(repo)["ref"] == release
    (repo / ".git/objects" / release[:2] / release[2:]).unlink()
    assert listing(repo)["status"] == "unknown"


def test_snapshot_never_fetches_promised_objects(repo, tmp_path):
    write(repo, BASE, RISK)
    commit(repo)
    git(repo, "config", "uploadpack.allowFilter", "true")
    clone = tmp_path / "partial"
    git(repo, "clone", "-q", "--no-checkout", "--filter=blob:none", repo.as_uri(), str(clone))
    scripts = clone / "scripts/process"
    shutil.copytree(repo / "scripts/process", scripts)
    objects = clone / ".git/objects"
    before = sorted(path.relative_to(objects) for path in objects.rglob("*"))
    trace = tmp_path / "trace.jsonl"
    assert listing(clone, env={**os.environ, "GIT_TRACE2_EVENT": str(trace)})["status"] == "unknown"
    assert sorted(path.relative_to(objects) for path in objects.rglob("*")) == before
    assert all("fetch" not in event.get("argv", []) for event in map(json.loads, trace.read_text().splitlines()))

    import shlex
    calls = tmp_path / "legacy-git-calls"
    env = fake_git(repo, f'echo "$1" >> {shlex.quote(str(calls))}\n'
                        'if [ "$1" = --no-lazy-fetch ]; then exit 129; fi')
    assert listing(repo, env=env)["status"] == "unknown"
    assert calls.read_text().splitlines() == ["--no-lazy-fetch"]


def test_cli_read_never_caches_records_in_the_checkout(repo):
    assert listing(repo)["status"] == "complete"
    assert not list((repo / "scripts/process").rglob("*.pyc"))


def test_cli_uses_repo_relative_record_roots_inside_a_subdirectory(repo):
    write(repo, BASE, RISK)
    commit(repo)
    result = cli(repo, "list", "--json", cwd=repo / "scripts")
    assert [risk["source"] for risk in json.loads(result.stdout)["risks"]] == [BASE]


@pytest.mark.skipif(os.name == "nt", reason="a literal colon requires a POSIX filename")
def test_execute_matches_the_actual_diff_path_without_removing_a_location_suffix(repo):
    write(repo, BASE, RISK)
    commit(repo)
    git(repo, "checkout", "-qb", "work")
    write(repo, "src/data.py:42", "a different file\n")
    commit(repo)
    assert listing(repo, "--files", "src/data.py:42")["risks"] == []
    code = ("from pathlib import Path; import risks, sys; "
            "assert risks.brief_note(Path.cwd(), sys.argv[1]) is None")
    tip = git(repo, "rev-parse", "HEAD").decode().strip()
    result = subprocess.run([sys.executable, "-c", code, tip], cwd=repo, capture_output=True,
                            text=True, env={**os.environ, "PYTHONPATH": str(repo / "scripts/process")})
    assert result.returncode == 0, result.stderr


def test_spec_prune_preserves_risk_ids_and_closures(render, tmp_path):
    out, spec, _log, prune = _probe_repo(render, tmp_path, "def test_x():\n    assert True\n")
    with (spec / "plan.md").open("a") as plan:
        plan.write("\n" + RISK)
    commit(out)
    assert [r["id"] for r in listing(out)["risks"]] == ["013-probe:R1"]
    write(out, CLOSER, "Closes-risk: 013-probe:R1\n")
    commit(out)
    assert listing(out)["risks"] == []
    result = prune()
    assert result.returncode == 0, result.stderr
    commit(out)
    assert listing(out)["risks"] == []
    assert listing(out)["unmatched_closes"] == []


def test_no_gate_imports_the_register(render_ro):
    out = render_ro({"project_name": "gate checks", "modules": dict.fromkeys(_BASE_DEFAULTS["modules"], True)})
    scripts = out / "scripts/process"
    assert (scripts / "check_feature_registry.py").is_file()
    for path in scripts.glob("*.py"):
        if not path.name.startswith(("check_", "attest", "gate_", "pre_push", "pre_commit", "finish")):
            continue
        tree = ast.parse(path.read_text())
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                assert all(alias.name != "risks" for alias in node.names), path
            elif isinstance(node, ast.ImportFrom):
                assert node.module != "risks", path
