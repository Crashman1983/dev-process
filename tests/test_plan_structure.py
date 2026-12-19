"""plan-structure gate (core, #278): an active Tier 2+ plan's structure is read when
it is written — EARS criteria with one `shall`, a planned test per criterion once
execution starts, the project's required sections, registered story ids, and no
open task at the merge. Only plans the branch adds are bound."""
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

PLANS = ".process-work/plans"
GOOD = ("# Plan\n\ntier: 2\nissue: #7\n\n## Decisions\n\n"
        "- AC-1: When the user saves, the editor shall keep the cursor.\n"
        "- AC-1: `tests/test_editor.py::test_cursor_kept`\n")


def _run(root, *, merge=False):
    env = {k: v for k, v in os.environ.items() if k not in ("PROCESS_PUSH_TARGETS", "PRE_COMMIT_REMOTE_BRANCH")}
    if merge:
        env["PROCESS_PUSH_TARGETS"] = "refs/heads/main"
    return subprocess.run([sys.executable, str(root / "scripts/process/check_plan_structure.py"), "."],
                          cwd=root, capture_output=True, text=True, env=env)


def _repo(out, data=None):
    """main with the render (and the project data, read at main), a feature branch with
    one commit: the range plans are new in."""
    from _helpers import init_repo
    if data is not None:
        (out / "docs/process/plan-structure.local.json").write_text(json.dumps(data))
    init_repo(out)
    _git(out, "checkout", "-qb", "feature")
    _git(out, "commit", "-q", "--allow-empty", "-m", "start")
    return out


def _plan(root, body, name="2026-10-21-7-editor.md"):
    p = root / PLANS / name
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(body, encoding="utf-8")
    return p


def _git(root, *args):
    subprocess.run(["git", "-C", str(root), "-c", "user.email=t@t", "-c", "user.name=t",
                    "-c", "commit.gpgsign=false", *args], check=True, capture_output=True)


def test_clean_render_and_a_good_plan_pass(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    assert _run(out).returncode == 0
    _plan(out, GOOD)
    r = _run(out, merge=True)
    assert r.returncode == 0 and "plan-structure: OK" in r.stdout, r.stdout


def test_owner_examples_and_reality_are_advisory_in_plan_structure(render, tmp_path):
    from test_form import OWNER_EXAMPLES, risky_form

    out = _repo(render(tmp_path, {"project_name": "demo", "modules": {"telemetry": True}}))
    _plan(out, risky_form().replace(OWNER_EXAMPLES, ""))
    result = _run(out)
    assert result.returncode == 0, result.stdout + result.stderr
    assert result.stdout.count("form.owner-examples") == 1
    [row] = [json.loads(line) for path in (out / ".git").glob("observations-*.jsonl")
             for line in path.read_text().splitlines()]
    assert (row["kind"], row["entry"], row["outcome"], row["rules"]) == (
        "form", "plan-structure", "observed", ["form.reality-unset"])


def test_a_shallow_clone_without_a_fork_point_refuses(render, tmp_path):
    """#302: a shallow clone holds origin/main but not the commit the branch forked from —
    which plans the branch adds is unknown, so the gate fails closed and names the remedy
    instead of noting no range and checking nothing. With the history fetched it checks."""
    src = _repo(render(tmp_path / "src", {"project_name": "demo"}))
    _git(src, "checkout", "-q", "main")
    (src / "m.txt").write_text("m\n")
    _git(src, "add", "-A")
    _git(src, "commit", "-qm", "main moves on")
    _git(src, "checkout", "-q", "feature")
    _plan(src, GOOD.replace("shall keep", "keeps"))  # a finding the gate must not miss
    _git(src, "add", "-A")
    _git(src, "commit", "-qm", "plan")
    _git(src, "checkout", "-q", "main")  # the remote's default branch is main
    dst = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--no-single-branch", "-b", "feature",
                    f"file://{src}", str(dst)], check=True, capture_output=True)
    r = _run(dst)
    assert r.returncode == 1 and "no fork point with origin/main" in r.stdout \
        and "git fetch --unshallow" in r.stdout and "no branch range" not in r.stdout, r.stdout
    _git(dst, "fetch", "-q", "--unshallow")
    r = _run(dst)
    assert r.returncode == 1 and "AC-1 has 0 ×" in r.stdout and "no fork point" not in r.stdout, r.stdout


def test_an_integration_ref_with_no_shared_history_refuses(render, tmp_path):
    """#302: not shallow, but the branch shares no commit with main (an orphan, or the fork
    not fetched): the ref is named, no `--unshallow` is offered to a full clone."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _git(out, "checkout", "-q", "--orphan", "orphan")
    _git(out, "commit", "-qm", "unrelated")
    _plan(out, GOOD)
    r = _run(out)
    assert r.returncode == 1 and "no fork point with main" in r.stdout \
        and "--unshallow" not in r.stdout and "no branch range" not in r.stdout, r.stdout


def test_no_integration_ref_or_on_it_stays_a_note(render, tmp_path):
    """#302 bound: without any integration ref (a new repo) or on the ref itself — a shallow
    clone of main included — there is no branch range and no plan is new: a note, no refusal."""
    out = render(tmp_path / "nomain", {"project_name": "demo"})
    _git(out, "init", "-q", "-b", "dev")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "base")
    _plan(out, GOOD.replace("shall keep", "keeps"))
    r = _run(out)
    assert r.returncode == 0 and "no branch range against an integration ref" in r.stdout, r.stdout
    src = _repo(render(tmp_path / "src", {"project_name": "demo"}))
    _git(src, "checkout", "-q", "main")
    _plan(src, GOOD.replace("shall keep", "keeps"))
    r = _run(src)
    assert r.returncode == 0 and "no branch range against an integration ref" in r.stdout, r.stdout
    dst = tmp_path / "shallow-main"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "-b", "main", f"file://{src}", str(dst)],
                   check=True, capture_output=True)
    _plan(dst, GOOD.replace("shall keep", "keeps"))
    r = _run(dst)
    assert r.returncode == 0 and "no branch range against an integration ref" in r.stdout, r.stdout


def test_a_criterion_needs_exactly_one_shall(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD.replace("shall keep the cursor", "shall keep the cursor and shall scroll"))
    r = _run(out)
    assert r.returncode == 1 and ":8: AC-1 has 2 ×" in r.stdout, r.stdout
    _plan(out, GOOD.replace("shall keep", "keeps"))
    assert "AC-1 has 0 ×" in _run(out).stdout


def test_a_project_names_its_own_shall_words(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}), {"shall_words": ["soll"]})
    _plan(out, GOOD.replace("the editor shall keep", "der Editor soll behalten"))
    assert _run(out).returncode == 0
    # cross-model review: the project's words add to `shall`, a bilingual plan is no false red
    _plan(out, GOOD + "- AC-2: When the user quits, the editor shall save.\n- AC-2: struck — later\n")
    assert _run(out).returncode == 0, _run(out).stdout


def test_an_id_twice_as_a_criterion_fails(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "- AC-1: When the user quits, the editor shall save.\n")
    r = _run(out)
    assert r.returncode == 1 and "AC-1 is named twice" in r.stdout, r.stdout


def test_the_planned_test_is_owed_from_the_first_push(render, tmp_path):
    """#327: two branches passed the branch push and the review with an untested criterion
    and failed only at the merge push — the test is owed with no task ticked, no merge target."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    body = GOOD.replace("- AC-1: `tests/test_editor.py::test_cursor_kept`\n", "")
    _plan(out, body)
    r = _run(out)
    assert r.returncode == 1 and "AC-1 names no planned test" in r.stdout, r.stdout
    for placeholder in ("<path>::<test>", "struck — <reason>", "struck — …"):
        _plan(out, body + f"- AC-1: {placeholder}\n")
        assert "AC-1 names no planned test" in _run(out).stdout, placeholder
    _plan(out, body + "\n- [x] T1 cursor\n")
    r = _run(out)
    assert r.returncode == 1 and "AC-1 names no planned test" in r.stdout, r.stdout
    _plan(out, body + "- AC-1: struck — the editor is gone\n")
    assert _run(out).returncode == 0
    # cross-model review: attest knows no `manual:` proof, so the plan gate offers none
    _plan(out, body + "\n- [x] T1 cursor\n- AC-1: manual: checked on the device\n")
    assert "AC-1 names no planned test" in _run(out).stdout


def test_an_open_task_blocks_only_the_merge(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n- [ ] T2 docs\n")
    assert _run(out).returncode == 0
    r = _run(out, merge=True)
    assert r.returncode == 1 and "open task at the merge" in r.stdout, r.stdout
    for settled in ("- [ ] T2 docs — struck: done in T1\n", "- [ ] T2 docs — moved: #9\n"):
        _plan(out, GOOD + "\n" + settled)
        assert _run(out, merge=True).returncode == 0, settled


def test_a_required_section_is_project_data(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}), {"sections": ["Anchor Delta"]})
    _plan(out, GOOD)
    r = _run(out)
    assert r.returncode == 1 and "no `## Anchor Delta` section" in r.stdout, r.stdout
    _plan(out, GOOD + "\n## Anchor Delta\n\nNone.\n")
    assert _run(out).returncode == 0


def test_a_story_must_be_in_the_registry(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}),
                {"story_id": r"ED-US-\d+", "registry": "docs/registry/*.json"})
    (out / "docs/registry").mkdir(parents=True)
    (out / "docs/registry/editor.json").write_text('{"stories": [{"id": "ED-US-1"}]}')
    _plan(out, GOOD + "\nStories: ED-US-1, ED-US-2\n")
    r = _run(out)
    assert r.returncode == 1 and "story ED-US-2 is not in the registry" in r.stdout \
        and "ED-US-1 is not" not in r.stdout, r.stdout


REGISTRY_LOCAL = "docs/process/feature-registry.local.json"


def _project_registry(out, *, local=True):
    """A capabilities registry (Kenni's keys) holding DOC-US-001; the module is on."""
    if local:
        (out / REGISTRY_LOCAL).write_text(json.dumps(
            {"layout": "capabilities", "root": "docs/feature-registry",
             "id_pattern": "^{prefix}-US-\\d{3}$"}))
    cap = out / "docs/feature-registry/documents"
    cap.mkdir(parents=True)
    (cap / "_capability.json").write_text(json.dumps(
        {"schema_version": 1, "capability": "documents", "prefix": "DOC",
         "notes": "ENG-US-002 is named here, but only stories count"}))
    (cap / "DOC-US-001.json").write_text(json.dumps({"id": "DOC-US-001"}))
    return out


def _with_registry_module(render, tmp_path):
    return render(tmp_path, {"project_name": "demo", "modules": {"feature_registry": True}})


def test_without_own_keys_the_project_registry_binds_story_ids(render, tmp_path):
    # v2.92 K3: no story_id/registry of its own, a registry config at the integration
    # ref — pattern and loader come from registry_config
    out = _repo(_project_registry(_with_registry_module(render, tmp_path)))
    _plan(out, GOOD + "\nStories: DOC-US-001\n")
    assert _run(out).returncode == 0
    _plan(out, GOOD + "\nStories: DOC-US-001, DOC-US-002, ENG-US-002\n")
    r = _run(out)
    assert r.returncode == 1 and "story DOC-US-002 is not in the registry" in r.stdout \
        and "story ENG-US-002 is not in the registry" in r.stdout \
        and "DOC-US-001 is not" not in r.stdout, r.stdout


def test_a_ref_off_the_strict_id_pattern_fails(render, tmp_path):
    # DOC-US-12 is a loose ref the strict pattern refuses; DOC-US-0012 is one ref,
    # never the registered DOC-US-001
    out = _repo(_project_registry(_with_registry_module(render, tmp_path)))
    for ref in ("DOC-US-12", "DOC-US-0012"):
        _plan(out, GOOD + f"\nStories: {ref}\n")
        r = _run(out)
        assert r.returncode == 1 and f"story {ref} does not match the registry's id pattern" in r.stdout, r.stdout


def test_a_plan_may_name_a_tombstone_but_not_a_deleted_story(render, tmp_path):
    # v2.99 G1 (#428 AC-2): a retired story stays as its tombstone, so its id stays known;
    # the project file stands at the integration ref, else the red half would check nothing
    out = _project_registry(_with_registry_module(render, tmp_path))
    stone = out / "docs/feature-registry/documents/DOC-US-002.json"
    stone.write_text(json.dumps({"id": "DOC-US-002", "acceptance": [], "retired": [{"id": "AC1"}],
                                 "retired_into": ["DOC-US-001"]}))
    out = _repo(out)
    _plan(out, GOOD + "\nStories: DOC-US-002\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    stone.unlink()
    r = _run(out)
    assert r.returncode == 1 and "story DOC-US-002 is not in the registry" in r.stdout, r.stdout


def test_a_registry_config_only_on_the_branch_binds_nothing(render, tmp_path):
    # a branch cannot set the pattern its own plan is checked against (MINOR-6)
    out = _repo(_project_registry(_with_registry_module(render, tmp_path), local=False))
    (out / REGISTRY_LOCAL).write_text(json.dumps(
        {"layout": "capabilities", "root": "docs/feature-registry",
         "id_pattern": "^{prefix}-US-\\d{3}$"}))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "registry config")
    _plan(out, GOOD + "\nStories: DOC-US-002\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_a_branch_loosening_the_registry_pattern_still_meets_mains(render, tmp_path):
    # v2.92 refute (MINOR-6): the config content is read at the integration ref too — a
    # branch that loosens `id_pattern` in the local file is judged by main's pattern
    out = _repo(_project_registry(_with_registry_module(render, tmp_path)))
    (out / REGISTRY_LOCAL).write_text(json.dumps(
        {"layout": "capabilities", "root": "docs/feature-registry",
         "id_pattern": "^{prefix}-US-\\d+$"}))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "loosen the pattern on the branch")
    _plan(out, GOOD + "\nStories: DOC-US-12\n")
    r = _run(out)
    assert r.returncode == 1 and "story DOC-US-12 does not match the registry's id pattern" in r.stdout, r.stdout


def test_a_half_set_own_key_keeps_the_projects_rule(render, tmp_path):
    # v2.92 code review: `story_id` set without `registry` was no story check before, and the
    # registry fallback must not take over — the project's own keys win, even half set
    out = _project_registry(_with_registry_module(render, tmp_path))
    (out / "docs/process/plan-structure.local.json").write_text(json.dumps({"story_id": "[A-Z]+-US-\\d+"}))
    out = _repo(out)
    _plan(out, GOOD + "\nStories: DOC-US-002\n")
    r = _run(out)
    assert r.returncode == 0 and "DOC-US-002" not in r.stdout, r.stdout


def test_a_registry_config_git_cannot_read_is_a_note(render, tmp_path):
    out = _repo(_project_registry(_with_registry_module(render, tmp_path)))
    blob = subprocess.run(["git", "-C", str(out), "rev-parse", f"main:{REGISTRY_LOCAL}"],
                          capture_output=True, text=True, check=True).stdout.strip()
    (out / ".git/objects" / blob[:2] / blob[2:]).unlink()
    _plan(out, GOOD + "\nStories: DOC-US-002\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    assert f"{REGISTRY_LOCAL} at the integration ref cannot be read" in r.stdout, r.stdout


def test_a_template_project_names_stories_as_before(render, tmp_path):
    # Wächter: no project registry file — STORY-0042 in a new plan is not checked
    out = _repo(_with_registry_module(render, tmp_path))
    _plan(out, GOOD + "\nStories: STORY-0042\n")
    r = _run(out)
    assert r.returncode == 0 and "STORY-0042" not in r.stdout, r.stdout


def test_fenced_criteria_are_quotation(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n```\n- AC-2: When x, y shall a and shall b.\n```\n")
    assert _run(out).returncode == 0


def test_a_decision_on_an_assumption_is_a_note(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "- DECISION 2026-10-21 agent: cache it [assumption] reads are rare\n")
    r = _run(out)
    assert r.returncode == 0 and "rests on an `[assumption]`" in r.stdout, r.stdout


def test_a_plan_already_on_main_is_history(render, tmp_path):
    """Only plans this branch adds are bound: the gate is no retroactive duty."""
    out = render(tmp_path, {"project_name": "demo"})
    _plan(out, GOOD.replace("shall keep", "keeps"))
    _git(out, "init", "-q", "-b", "main")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "base")
    _git(out, "checkout", "-qb", "feature")
    assert _run(out).returncode == 0  # on main's tip: no range, nothing new
    _plan(out, GOOD.replace("shall keep", "keeps"), name="2026-10-22-8-new.md")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "new plan")
    r = _run(out)
    assert r.returncode == 1 and "8-new.md" in r.stdout and "7-editor" not in r.stdout, r.stdout


def test_gate_runner_registers_plan_structure_as_core(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    r = subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py"), "--list"],
                       cwd=out, capture_output=True, text=True)
    assert "plan-structure" in r.stdout.splitlines(), r.stdout


def test_a_branch_cannot_lift_its_own_duty(render, tmp_path):
    """The data is read at the integration ref: a branch that drops a required section
    from the file still owes it."""
    out = _repo(render(tmp_path, {"project_name": "demo"}), {"sections": ["Anchor Delta"]})
    (out / "docs/process/plan-structure.local.json").write_text(json.dumps({"sections": []}))
    _plan(out, GOOD)
    assert "no `## Anchor Delta` section" in _run(out).stdout


def test_project_data_that_is_no_json_fails(render, tmp_path):
    """M3: a broken data file is a problem, not "no project rules"."""
    out = render(tmp_path, {"project_name": "demo"})
    (out / "docs/process/plan-structure.local.json").write_text("{not json")
    _repo(out)
    _plan(out, GOOD)
    r = _run(out)
    assert r.returncode == 1 and "is not valid JSON" in r.stdout, r.stdout


def test_project_data_git_cannot_read_fails_closed(render, tmp_path):
    """Refute of #278: a failed `git show` read as "no data" and lifted every section."""
    out = _repo(render(tmp_path, {"project_name": "demo"}), {"sections": ["Anchor Delta"]})
    blob = subprocess.run(["git", "-C", str(out), "rev-parse", "main:docs/process/plan-structure.local.json"],
                          capture_output=True, text=True, check=True).stdout.strip()
    (out / ".git/objects" / blob[:2] / blob[2:]).unlink()
    _plan(out, GOOD)
    r = _run(out)
    assert r.returncode == 1 and "cannot be read" in r.stdout, r.stdout


def test_a_replaced_fork_point_does_not_unbind_a_plan(render, tmp_path):
    """Refute of #278: `git replace` of main with a commit holding the plan made it read
    as already merged; the gate reads git as every gate does (no replace objects)."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD.replace("shall keep", "keeps"))
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "plan")
    fake = subprocess.run(["git", "-C", str(out), "rev-parse", "HEAD"], capture_output=True, text=True,
                          check=True).stdout.strip()
    _git(out, "replace", "main", fake)
    r = _run(out)
    assert r.returncode == 1 and "AC-1 has 0" in r.stdout, r.stdout


def test_a_tier_one_plan_is_not_bound_and_a_stub_raised_to_tier_two_is(render, tmp_path):
    """M4 and refute of #278: below Tier 2 the gate reads nothing; a Tier 1 stub on main
    rewritten to Tier 2 here is written here, so it is bound."""
    out = render(tmp_path, {"project_name": "demo"})
    _plan(out, GOOD.replace("tier: 2", "tier: 1").replace("shall keep", "keeps"))
    _repo(out)
    assert _run(out).returncode == 0
    _plan(out, GOOD.replace("shall keep", "keeps"))
    r = _run(out)
    assert r.returncode == 1 and "AC-1 has 0" in r.stdout, r.stdout


def test_a_finding_names_the_files_own_line_behind_a_fence(render, tmp_path):
    """Refute of #278: line numbers were counted over the text with fences removed."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    fence = "```\nexample one\nexample two\n```\n"
    _plan(out, GOOD.replace("## Decisions\n\n", "## Decisions\n\n" + fence).replace("shall keep", "keeps"))
    r = _run(out)
    assert ":12: AC-1 has 0" in r.stdout, r.stdout


def test_every_list_marker_opens_a_task_for_every_reader(render, tmp_path):
    """Refute of #278: `* [ ]` was open for plan-structure and closed for the review gate;
    one grammar, owned by check_review."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n* [ ] T2 docs\n")
    r = _run(out, merge=True)
    assert r.returncode == 1 and "open task at the merge" in r.stdout, r.stdout
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import importlib
        sys.modules.pop("check_review", None)
        cr = importlib.import_module("check_review")
        assert cr.UNCHECKED.search("* [ ] T2 docs\n")
    finally:
        sys.path.remove(str(out / "scripts/process"))
        sys.modules.pop("check_review", None)


def test_a_registry_of_one_file_is_read(render, tmp_path):
    """Cross-model review: a `registry` without `*` walked a file as a folder and read no id."""
    out = _repo(render(tmp_path, {"project_name": "demo"}),
                {"story_id": r"ED-US-\d+", "registry": "docs/stories.json"})
    (out / "docs/stories.json").write_text('{"stories": [{"id": "ED-US-1"}]}')
    _plan(out, GOOD + "\nStories: ED-US-1\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_a_plan_the_branch_archived_is_read_at_the_merge(render, tmp_path):
    """Cross-model review: /finish archives before the merge push, and only active plans
    were read — the open-task rule never fired on the normal route."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n- [ ] T2 docs\n", name="archive/2026-10-21-7-editor.md")
    r = _run(out, merge=True)
    assert r.returncode == 1 and "archive/2026-10-21-7-editor.md" in r.stdout \
        and "open task at the merge" in r.stdout, r.stdout


def test_an_old_plan_finish_archives_stays_history(render, tmp_path):
    """Cross-model review, delta round: reading the archive bound an old plan as new once
    /finish moved it there — it is judged where it lived at the integration ref."""
    out = render(tmp_path, {"project_name": "demo"})
    _plan(out, GOOD.replace("shall keep", "keeps") + "\n- [ ] T2 docs\n")
    _repo(out)
    old = out / PLANS / "2026-10-21-7-editor.md"
    (out / PLANS / "archive").mkdir(parents=True, exist_ok=True)
    old.rename(out / PLANS / "archive" / old.name)
    r = _run(out, merge=True)
    assert r.returncode == 0, r.stdout


def test_a_spec_plan_publish_and_prune_archives_stays_history(render, tmp_path):
    """#343: `tidy --apply` (publish_and_prune) copies `specs/<slug>/plan.md` to
    `archive/<slug>.md` and prunes the spec; the push failed `plan-structure` because that
    prior home was not one the gate looked at — old plans were judged by today's rules."""
    out = render(tmp_path, {"project_name": "demo"})
    spec = out / "specs/2739-fail-closed/plan.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(GOOD.replace("shall keep", "keeps") + "\n- [ ] T2 docs\n", encoding="utf-8")
    _repo(out)
    _plan(out, spec.read_text(encoding="utf-8"), name="archive/2739-fail-closed.md")
    _git(out, "rm", "-r", "-q", "specs/2739-fail-closed")
    r = _run(out, merge=True)
    assert r.returncode == 0, r.stdout


def test_an_archived_plan_without_a_prior_home_is_still_judged(render, tmp_path):
    """#343 AC-2: a spec of another name at the ref does not make an archived plan history."""
    out = render(tmp_path, {"project_name": "demo"})
    spec = out / "specs/2740-other/plan.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(GOOD, encoding="utf-8")
    _repo(out)
    _plan(out, GOOD.replace("shall keep", "keeps"), name="archive/2739-fail-closed.md")
    r = _run(out)
    assert r.returncode == 1 and "archive/2739-fail-closed.md" in r.stdout, r.stdout


def test_new_work_under_the_slug_of_an_old_spec_plan_is_still_judged(render, tmp_path):
    """#343 review: a spec plan of the same slug at the ref made ANY archived plan of that
    name history — new work could pass under an old name. Only the copy publish_and_prune
    makes (the same text) is history."""
    out = render(tmp_path, {"project_name": "demo"})
    spec = out / "specs/2739-fail-closed/plan.md"
    spec.parent.mkdir(parents=True)
    spec.write_text(GOOD, encoding="utf-8")
    _repo(out)
    _plan(out, GOOD.replace("shall keep", "keeps") + "\n- new work\n", name="archive/2739-fail-closed.md")
    r = _run(out)
    assert r.returncode == 1 and "archive/2739-fail-closed.md" in r.stdout, r.stdout


# --- #293 AC-1: a declared `## Transitions` section carries its table ---------------

TABLE = ("\n## Transitions\n\n"
         "| State | Event | Result | Test |\n"
         "|---|---|---|---|\n"
         "| draft | submit | in review | `tests/test_order.py::test_submit_starts_review` |\n"
         "| in review | approve | approved | `tests/test_order.py::test_decision_ends_review` |\n"
         "| in review | reject | draft | `tests/test_order.py::test_decision_ends_review` |\n"
         "| approved | submit | forbidden | struck — approval is final in this release |\n")
ROWS = TABLE.split("\n\n", 1)[1]  # the table alone
# #312: the invariant beside the table, read from the right (a separator in the statement)
INV = ("\nInvariant: an order in review has one open decision — never two — "
       "owner: `orders.review:decide` — tests/test_order.py::test_one_open_decision\n")


def test_a_valid_transitions_table_passes(render, tmp_path):
    """Rows of one equivalence class may name the same test; a struck row names its reason."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + TABLE + INV + "\n- [x] T1 states\n")
    r = _run(out, merge=True)
    assert r.returncode == 0 and "plan-structure: OK" in r.stdout, r.stdout


def test_a_transitions_section_without_a_table_fails(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n## Transitions\n\nDraft goes to review on submit.\n\n## Next\n\n" + ROWS)
    r = _run(out)
    assert r.returncode == 1 and ":11: `## Transitions` has no table" in r.stdout, r.stdout


def test_a_transitions_table_without_a_test_column_fails(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n## Transitions\n\n| State | Event | Result |\n|---|---|---|\n| a | b | c |\n")
    r = _run(out)
    assert r.returncode == 1 and ":13: the transitions table has no `Test` column" in r.stdout, r.stdout
    _plan(out, GOOD + "\n## Transitions\n\n| State | Test |\n|---|---|\n| a | struck — later |\n")
    r = _run(out)
    assert r.returncode == 1 and ":13: the transitions table needs a `Test` column and at least two others" \
        in r.stdout, r.stdout


def test_a_delimiter_row_shorter_than_the_header_is_a_finding(render, tmp_path):
    """#308: GFM reads a table only when header and delimiter name the same number of
    cells; a short delimiter must not borrow the header's width."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    table = "| State | Result | Test |\n|---|---|---|\n| draft | in review | struck — later |\n"
    _plan(out, GOOD + "\n## Transitions\n\n" + table + INV)
    assert _run(out).returncode == 0, _run(out).stdout
    _plan(out, GOOD + "\n## Transitions\n\n" + table.replace("|---|---|---|", "|---|---|"))
    r = _run(out)
    assert r.returncode == 1 and ":13: the transitions table" in r.stdout, r.stdout
    assert "3 header cells" in r.stdout and "2 delimiter cells" in r.stdout, r.stdout


def test_a_transitions_row_with_an_empty_cell_fails(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    for row in ("| draft |  | review | struck — later |\n", "| draft | submit | … | struck — later |\n",
                "| draft | submit | review |\n"):
        _plan(out, GOOD + "\n## Transitions\n\n| State | Event | Result | Test |\n|---|---|---|---|\n" + row)
        r = _run(out)
        assert r.returncode == 1 and ":15: transitions row" in r.stdout, (row, r.stdout)


def test_the_test_cell_names_a_test_from_the_first_push(render, tmp_path):
    """#327: a placeholder test cell is refused while the plan is still being written — no
    ticked task, no merge target."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    table = ("\n## Transitions\n\n| State | Event | Result | Test |\n|---|---|---|---|\n| a | b | c | to do |\n"
             + INV)
    _plan(out, GOOD + table)
    r = _run(out)
    assert r.returncode == 1 and ":15: transitions row names no test" in r.stdout, r.stdout
    _plan(out, GOOD + table + "\n- [x] T1 states\n")
    assert ":15: transitions row names no test" in _run(out).stdout
    assert "names no test" in _run(out, merge=True).stdout  # the merge push owes it too
    for placeholder in ("struck — <reason>", "struck — …", "struck", "struck — todo", "<path>::<test>"):
        _plan(out, GOOD + table.replace("to do", placeholder))
        assert "names no test" in _run(out).stdout, placeholder
    # one placeholder rule with the record readers (`check_review.PLACEHOLDER`): a word is prose
    _plan(out, GOOD + table.replace("to do", "struck — Todo-Liste kommt erst später"))
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_a_deeper_transitions_heading_reads_its_own_section(render, tmp_path):
    """`### Transitions (…)` is the same rule; its section ends at the next heading of
    the same or a higher level, a deeper one stays inside."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n### Transitions (order lifecycle)\n\n#### Rows\n\n" + ROWS + INV + "\n### Next\n\nprose\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    _plan(out, GOOD + "\n### Transitions (order lifecycle)\n\nprose\n\n## Next\n\n" + ROWS)
    assert "`### Transitions (order lifecycle)` has no table" in _run(out).stdout


def test_a_plan_without_transitions_and_a_fenced_table_are_untouched(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n```\n## Transitions\n\n| State | Event |\n|---|---|\n| a |  |\n```\n- [x] T1\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    # a fenced table under a live heading is quotation: the section has none
    _plan(out, GOOD + "\n## Transitions\n\n```\n" + ROWS + "```\n")
    assert "`## Transitions` has no table" in _run(out).stdout


def test_the_copied_design_template_passes(render, tmp_path):
    """The template's example is what a plan copies: it must pass the gate it teaches,
    test cells included."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    design = (out / "docs/process/design-template.md").read_text()
    section = "## Transitions" + design.split("## Transitions", 1)[1].split("\n## ", 1)[0]
    assert "| Test |" in section and "one test per row" in section
    assert "rows of one equivalence class may name the same test" in section
    assert "\nInvariant: " in section and "from the first push" in section  # #312, #327
    # v2.133 I: the example's invariant is an observable result with its distinguishing case
    assert ("Invariant: an order has at most one open review (ADR 0007): a submit during review is refused, "
            "one after rejection opens a new one — owner:") in section
    assert "| in review | submit | forbidden | tests/test_order.py::test_one_open_review |" in section
    # v2.133 I1: an equivalent caller reuses the governing proof; the line cites its record
    assert "| in review | import opens a review | forbidden | tests/test_order.py::test_one_open_review |" in section
    assert "cite it and reuse its test" in section
    _plan(out, GOOD + "\n" + section + "\n- [x] T1 states\n")
    r = _run(out, merge=True)
    assert r.returncode == 0, r.stdout
    # /plan asks for the section where state work is planned, with what goes beside it
    plan = " ".join((out / ".claude/commands/plan.md").read_text().split())
    for words in ("concurrency, a lifecycle, a state machine, a guard or a parser", "`## Transitions`",
                  "the invariant and its one owner", "Who else reads or writes what you change?",
                  "rows of one equivalence class may name the same test"):
        assert words in plan, words


def _spec(root, body, tasks=None, name="001-orders"):
    d = root / "specs" / name
    d.mkdir(parents=True, exist_ok=True)
    (d / "plan.md").write_text(body, encoding="utf-8")
    if tasks is not None:
        (d / "tasks.md").write_text(tasks, encoding="utf-8")


SPEC_BAD = "# Plan\n\ntier: 2\nissue: #7\n\n## Transitions\n\n| State | Event | Result |\n|---|---|---|\n| a | b | c |\n"


def test_a_new_spec_kit_plan_is_bound_without_a_plan_folder(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    shutil.rmtree(out / PLANS)
    _repo(out)
    _spec(out, SPEC_BAD)
    r = _run(out)
    assert r.returncode == 1 and "specs/001-orders/plan.md:8: the transitions table has no `Test`" \
        in r.stdout, r.stdout
    # #327: its test cells are owed from the first push, whatever tasks.md has ticked
    good = SPEC_BAD.replace("| Result |\n|---|---|---|\n| a | b | c |",
                            "| Result | Test |\n|---|---|---|---|\n| a | b | c | to do |")
    _spec(out, good + INV, tasks="- [ ] T1 states\n")
    assert "specs/001-orders/plan.md:10: transitions row names no test" in _run(out).stdout
    good = good.replace("to do", "`tests/test_orders.py::test_c`")
    _spec(out, good + INV, tasks="- [ ] T1 states\n")
    assert _run(out).returncode == 0, _run(out).stdout
    # #312: the invariant line holds for a Spec Kit plan's section too
    _spec(out, good)
    assert "specs/001-orders/plan.md:6: `## Transitions` has no `Invariant:` line" in _run(out).stdout
    # below Tier 2 it is not bound; the plan folder's other rules stay off spec plans
    _spec(out, SPEC_BAD.replace("tier: 2", "tier: 1"))
    assert _run(out).returncode == 0
    _spec(out, "# Plan\n\ntier: 2\n\n- AC-1: When x, y keeps z.\n- [ ] T1 open\n")
    assert _run(out, merge=True).returncode == 0


def test_a_spec_kit_plan_at_the_ref_is_history(render, tmp_path):
    out = render(tmp_path, {"project_name": "demo"})
    _spec(out, SPEC_BAD)
    _repo(out)
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_a_spec_kit_stub_raised_to_tier_two_is_bound(render, tmp_path):
    """The plan folder's rule holds for Spec Kit plans: below Tier 2 at the ref and
    raised here, the plan is the branch's to answer for."""
    out = render(tmp_path, {"project_name": "demo"})
    _spec(out, "# Plan\n\ntier: 1\n")
    _repo(out)
    _spec(out, SPEC_BAD)
    r = _run(out)
    assert r.returncode == 1 and "specs/001-orders/plan.md:8: the transitions table has no `Test`" \
        in r.stdout, r.stdout


def _plan_structure_doc(out: Path) -> str:
    import importlib.util
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        spec = importlib.util.spec_from_file_location("plan_structure_doc",
                                                      out / "scripts/process/check_plan_structure.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        return mod.__doc__
    finally:
        sys.path.remove(str(out / "scripts/process"))


def test_the_docstring_states_the_heading_rule(render, tmp_path):
    """#303 AC-3: the docstring states the rule the gate enforces, not a looser one."""
    out = render(tmp_path, {"project_name": "demo"})
    doc = _plan_structure_doc(out)
    assert "any depth" not in doc
    assert "level 2 or deeper" in doc
    assert "a setext heading ends a section but opens none" in doc


def test_a_level_one_transitions_heading_is_not_bound(render, tmp_path):
    """The plan title level is not a Transitions section; the gate stays green."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n# Transitions\n\nno table\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_bundle_and_gate_read_one_transitions_heading(render, tmp_path):
    """One owner for the heading rule (check_review): the bundle's note and the gate
    agree on every heading form."""
    out = render(tmp_path, {"project_name": "demo"})
    names = ("check_review", "check_plan_structure", "make_review_bundle", "attest_evidence")
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import importlib
        for name in names:
            sys.modules.pop(name, None)
        cr = importlib.import_module("check_review")
        ps = importlib.import_module("check_plan_structure")
        mb = importlib.import_module("make_review_bundle")
        assert ps.TRANSITIONS_HEADING is cr.TRANSITIONS_HEADING
        words = "the state changes on each event"
        for heading in ("## Transitions", "### Transitions (lifecycle)", "#### Transitions",
                        "# Transitions", "## Transition table", "##Transitions", "## Transitions:",
                        "   ## Transitions", "    ## Transitions"):
            text = f"{words}\n\n{heading}\n\nprose\n"
            owned = bool(cr.TRANSITIONS_HEADING.search(text))
            assert (mb._transitions_note(text, mb.TRANSITION_VOCABULARY) is None) is owned, heading
            assert bool(ps.transitions_findings("p.md", text, need_tests=False)) is owned, heading
    finally:
        sys.path.remove(str(out / "scripts/process"))
        for name in names:
            sys.modules.pop(name, None)


# --- v2.77 refute round 1: what a reader sees is what the gate reads ------------------

HDR = "| State | Event | Result | Test |\n|---|---|---|---|\n"
ROW = "| draft | submit | in review | `tests/test_order.py::test_submit` |\n"
TICK = "\n- [x] T1 states\n"


def test_a_transitions_table_without_a_row_fails(render, tmp_path):
    """Header and delimiter alone state no transition: not even at the merge do they pass."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n## Transitions\n\n" + HDR + TICK)
    r = _run(out, merge=True)
    assert r.returncode == 1 and ":13: the transitions table has no row" in r.stdout, r.stdout
    _plan(out, GOOD + "\n## Transitions\n\n" + HDR)
    assert ":13: the transitions table has no row" in _run(out).stdout


def test_an_html_comment_hides_a_section_and_its_table(render, tmp_path):
    """A commented-out section is no section; a table inside a comment is no table; a
    finding after a comment names the file's own line."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n<!--\n## Transitions\n\n(no state work here)\n-->\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout
    _plan(out, GOOD + "\n## Transitions\n\nDraft goes to review.\n\n<!--\n" + HDR + ROW + "-->\n")
    r = _run(out)
    assert r.returncode == 1 and ":11: `## Transitions` has no table" in r.stdout, r.stdout
    _plan(out, GOOD + "\n## Transitions <!-- states -->\n\nSee <!-- one\ncomment --> below.\n\n" + HDR
          + "| draft |  | in review | struck — later |\n")
    r = _run(out)
    assert r.returncode == 1 and ":18: transitions row leaves `Event` empty" in r.stdout, r.stdout


def test_an_inventory_table_beside_the_transitions_table_passes(render, tmp_path):
    """The writer and reader inventory /plan asks for beside the table needs no `Test`
    column; a section where no table has one fails."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    inventory = "\n### Writers and readers\n\n| Role | Site |\n|---|---|\n| writer | src/a.py:10 |\n"
    _plan(out, GOOD + "\n## Transitions\n\n" + HDR + ROW + INV + inventory + TICK)
    r = _run(out, merge=True)
    assert r.returncode == 0, r.stdout
    _plan(out, GOOD + "\n## Transitions\n\n| State | Event | Result |\n|---|---|---|\n| a | b | c |\n" + inventory)
    r = _run(out)
    assert r.returncode == 1 and ":13: the transitions table has no `Test` column" in r.stdout, r.stdout


def test_a_test_column_in_a_later_table_lends_the_first_none(render, tmp_path):
    """The section's first table is the transitions table: a `Test` column in an inventory
    after it is no way around a state table without one (v2.77 cross-model review)."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    later = "\n### Writers and readers\n\n| Writer | Site | Test |\n|---|---|---|\n| w | src/a.py:10 | `tests/test_a.py::t` |\n"
    _plan(out, GOOD + "\n## Transitions\n\n| State | Event | Result |\n|---|---|---|\n| a | b | c |\n" + later)
    r = _run(out)
    assert r.returncode == 1 and "the transitions table has no `Test` column" in r.stdout, r.stdout
    _plan(out, GOOD + "\n## Transitions\n\n" + HDR + later)  # the first table, empty
    r = _run(out)
    assert r.returncode == 1 and "has no row" in r.stdout, r.stdout


def test_a_later_table_with_a_test_column_is_read_too(render, tmp_path):
    """A first table with a `Test` column answers for itself, not for a state table below
    it: every table of the section with a `Test` column is read (v2.77 cross-model review,
    round 2)."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    first = "| Writer | Site | Test |\n|---|---|---|\n| w | src/a.py:10 | `tests/test_a.py::t` |\n"
    _plan(out, GOOD + "\n## Transitions\n\n" + first + "\n" + HDR + "| draft | submit | in review |  |\n")
    r = _run(out)
    assert r.returncode == 1 and "transitions row leaves `Test` empty" in r.stdout, r.stdout
    _plan(out, GOOD + "\n## Transitions\n\n" + first + "\n" + HDR + ROW + INV + TICK)
    assert _run(out, merge=True).returncode == 0


def test_the_test_column_may_be_named_tests(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    for name in ("Tests", "Test(s)", "test(s)", "TEST", "**Tests**"):
        _plan(out, GOOD + f"\n## Transitions\n\n| State | Event | Result | {name} |\n|---|---|---|---|\n" + ROW + INV + TICK)
        r = _run(out, merge=True)
        assert r.returncode == 0, (name, r.stdout)


def test_an_indented_heading_is_a_heading(render, tmp_path):
    """Up to three spaces in, `## Transitions` opens the section and `## Next` ends it;
    four spaces in, it is indented code."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n   ## Transitions\n\nprose only\n")
    r = _run(out)
    assert r.returncode == 1 and ":11: `## Transitions` has no table" in r.stdout, r.stdout
    _plan(out, GOOD + "\n## Transitions\n\nprose only\n\n   ## Next\n\n" + HDR + ROW)
    assert ":11: `## Transitions` has no table" in _run(out).stdout
    _plan(out, GOOD + "\n    ## Transitions\n\nprose only\n")
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_a_setext_heading_ends_the_section(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    for underline in ("-----", "====="):
        _plan(out, GOOD + f"\n## Transitions\n\nprose only\n\nOther\n{underline}\n\n" + HDR + ROW)
        r = _run(out)
        assert r.returncode == 1 and ":11: `## Transitions` has no table" in r.stdout, (underline, r.stdout)
    # a deeper section ends at a setext level-2 heading too; a thematic break ends nothing
    _plan(out, GOOD + "\n### Transitions\n\nprose only\n\nOther\n---\n\n" + HDR + ROW)
    assert "`### Transitions` has no table" in _run(out).stdout
    _plan(out, GOOD + "\n## Transitions\n\nprose only\n\n---\n\n" + HDR + ROW + INV + TICK)
    r = _run(out, merge=True)
    assert r.returncode == 0, r.stdout


def test_a_table_without_outer_pipes_is_a_table(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n## Transitions\n\nState | Event | Result | Test\n---|---|---|---\n"
          "draft | submit | review | `tests/x.py::test_submit`\n" + INV + TICK)
    r = _run(out, merge=True)
    assert r.returncode == 0, r.stdout
    _plan(out, GOOD + "\n## Transitions\n\nState | Event | Result | Test\n:--- | --- | --- | ---\n"
          "draft |  | review | struck — later\n")
    r = _run(out)
    assert r.returncode == 1 and ":15: transitions row leaves `Event` empty" in r.stdout, r.stdout


# --- v2.79 C2 (#312): the Transitions section names its invariant ---------------------

SECTION = "\n## Transitions\n\n" + HDR + ROW  # the heading at line 11, the row at line 15


def _invariant(out, *lines):
    """The plan with SECTION and each line after a blank one: the first at line 17."""
    _plan(out, GOOD + SECTION + "".join(f"\n{line}\n" for line in lines))
    return _run(out)


def test_a_transitions_section_names_its_invariant(render, tmp_path):
    """#312 AC-1: the plans that converged named their invariant; the table alone did not."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    r = _invariant(out)
    assert r.returncode == 1 and (":11: `## Transitions` has no `Invariant:` line — name the invariant, "
                                  "its owner and its test, or `Invariant: none — <reason>`") in r.stdout, r.stdout
    for line in ("Invariant: none — the order has one writer and no event order",
                 "- Invariant: none -- a pure parser, no state",
                 "Invariant: none – read-only view"):
        r = _invariant(out, line)
        assert r.returncode == 0, (line, r.stdout)


def test_the_invariant_line_is_read_from_the_right(render, tmp_path):
    """Plan review round 6: the statement may hold a separator, the owner may stand in
    backticks, the test may be struck with its reason."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    for line in ("Invariant: a draft — once submitted — has one review — owner: orders.submit "
                 "— tests/test_order.py::test_one_review",
                 "* Invariant: one review per order -- owner: `src/orders.py:submit` -- "
                 "`tests/test_order.py::test_one_review`",
                 "Invariant: the owner: field is set once – owner: orders.Order.assign – "
                 "struck — the field is frozen in this release",
                 "Invariant: one review — owner: orders.submit — struck: covered by the table"):
        r = _invariant(out, line)
        assert r.returncode == 0, (line, r.stdout)


def test_an_invariant_line_with_a_placeholder_fails(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    for line, part in (("Invariant: <statement> — owner: orders.submit — tests/t.py::test_a", "statement"),
                       ("Invariant: … — owner: orders.submit — tests/t.py::test_a", "statement"),
                       ("Invariant: — owner: orders.submit — tests/t.py::test_a", "statement"),
                       ("Invariant: one review — owner: <owner> — tests/t.py::test_a", "owner"),
                       ("Invariant: one review — owner: `TODO` — tests/t.py::test_a", "owner"),
                       ("Invariant: none — <reason>", "reason"),
                       ("Invariant: none — todo", "reason"),
                       ("Invariant: none", "reason")):
        r = _invariant(out, line)
        assert r.returncode == 1 and f":17: the `Invariant:` line leaves its {part} a placeholder" \
            in r.stdout, (line, r.stdout)


def test_an_invariant_line_without_a_test_fails(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    for line in ("Invariant: one review — owner: orders.submit",
                 "Invariant: one review — owner: orders.submit — <path>::<test>",
                 "Invariant: one review — owner: orders.submit — struck — <reason>",
                 "Invariant: one review — owner: orders.submit — tested by hand"):
        r = _invariant(out, line)
        assert r.returncode == 1 and ":17: the `Invariant:` line names no test" in r.stdout, (line, r.stdout)


def test_a_line_that_starts_like_an_invariant_follows_one_form(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    for line in ("Invariant:", "Invariant: one review per order",
                 "Invariant: one review — tests/test_order.py::test_one_review",
                 "Invariant: one review — owner: the order service — tests/t.py::test_a",
                 "Invariant: one review — owner: orders.submit tests/t.py::test_a"):
        r = _invariant(out, line)
        assert r.returncode == 1 and ":17: the `Invariant:` line follows neither form" in r.stdout, \
            (line, r.stdout)


def test_every_invariant_line_is_read(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    good = "Invariant: one review — owner: orders.submit — tests/t.py::test_a"
    r = _invariant(out, good, good.replace("one review", "one decision"))
    assert r.returncode == 0, r.stdout
    r = _invariant(out, good, "Invariant: one decision — owner: <owner> — tests/t.py::test_b")
    assert r.returncode == 1 and ":19: the `Invariant:` line leaves its owner a placeholder" in r.stdout, \
        r.stdout


def test_an_invariant_in_a_table_or_a_fence_does_not_count(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    line = "Invariant: one review — owner: orders.submit — tests/t.py::test_a"
    for aside in (f"{line} | Site\n---|---\nwriter | src/a.py:10",  # an inventory table's header row
                  f"```\n{line}\n```"):
        r = _invariant(out, aside)
        assert r.returncode == 1 and "has no `Invariant:` line" in r.stdout, (aside, r.stdout)


def test_an_invariant_in_an_indented_code_block_does_not_count(render, tmp_path):
    """Fix round 1: four spaces in (or a tab) is indented code, as the gate reads a table
    row or a heading — it renders as code, not as the plan's invariant."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    line = "Invariant: one review — owner: orders.submit — tests/t.py::test_a"
    for indent in ("    ", "        ", "\t", "  \t"):
        r = _invariant(out, indent + line)
        assert r.returncode == 1 and "has no `Invariant:` line" in r.stdout, (repr(indent), r.stdout)
    r = _invariant(out, "   " + line)  # three spaces in: still a paragraph
    assert r.returncode == 0, r.stdout


# --- v2.102 (#443): a plan's headings are the rendered ones; ambiguity asks -------------

def test_a_required_section_is_one_a_reader_sees(render, tmp_path):
    """v2.102 named changes: a heading in an HTML comment fills no required section; one
    up to three spaces in does (`markdown_read.headings`)."""
    out = _repo(render(tmp_path, {"project_name": "demo"}), {"sections": ["Anchor Delta"]})
    _plan(out, GOOD + "\n<!--\n## Anchor Delta\n-->\n")
    r = _run(out)
    assert r.returncode == 1 and "no `## Anchor Delta` section" in r.stdout, r.stdout
    _plan(out, GOOD + "\n   ## Anchor delta (none) ##\n\nNone.\n")  # prefix and case, as before
    r = _run(out)
    assert r.returncode == 0, r.stdout


def test_a_plan_that_reads_two_ways_is_hard(render, tmp_path):
    """#443 AC-3..AC-5, through `markdown_read.ambiguity_problem`: the file's own line."""
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    for tail, needle in (("```md\n```suffix\n## Transitions\n```\n", "line 13 reads as text, but as quoted"),
                         ("<!--\n```\n-->\n\n## Transitions\n",
                          "line 12: a code fence stands inside the HTML comment opened on line 11"),
                         ("## Transitions None\n", "line 11 holds a line separator (U+2028)")):
        _plan(out, GOOD + "\n" + tail)
        r = _run(out)
        assert r.returncode == 1 and f"2026-10-21-7-editor.md: {needle}" in r.stdout, r.stdout


def test_moved_to_issue_passes_the_gate(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n- AC-7: moved to #12\n")
    result = _run(out, merge=True)
    assert result.returncode == 0, result.stdout


def test_zero_shall_finding_prints_ac_forms(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n- AC-7: moved to #12.\n")
    result = _run(out, merge=True)
    assert result.returncode == 1 and "0 × `shall`" in result.stdout, result.stdout
    assert "accepted AC forms" in result.stdout and "DoD-deviation: open AC-<id>" in result.stdout


def test_transitions_cell_does_not_take_moved(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + TABLE.replace("`tests/test_order.py::test_submit_starts_review`", "moved to #12") + INV)
    result = _run(out, merge=True)
    assert result.returncode == 1 and "transitions row names no test" in result.stdout, result.stdout


def test_marked_plan_form_is_checked_only_in_the_bound_push_loop(render, tmp_path):
    """AC-10. Intrinsic checks at commit do not create a new no-range duty."""
    from test_form import sealed

    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, "# Plan\n\ntier: 2\n\n" + sealed().replace("seal=", "seal=0"))
    r = _run(out)
    assert r.returncode == 1 and "form" in r.stdout and "seal" in r.stdout, r.stdout
    _git(out, "checkout", "-q", "main")
    r = _run(out)
    assert r.returncode == 0 and "no branch range" in r.stdout, r.stdout


def test_289_table_row_layouts():
    """AC-11: both layouts, duplicates, malformed rows, strikes and citations."""
    from _helpers import TEMPLATE_SCRIPTS, load_script

    mod = load_script(TEMPLATE_SCRIPTS / "check_plan_structure.py")
    table = ("## Acceptance criteria\n\n| Id | Requirement | Proof |\n| --- | --- | --- |\n"
             "| AC-1: When opened, the app shall load | tests/test_app.py::test_open |\n"
             "| AC-2 | When closed, the app shall stop | tests/test_app.py::test_close |\n"
             "| ~~AC-3~~ | struck — superseded |\n"
             "| See also | AC-9 is cited in another cell |\n")
    assert not mod.criteria_findings("plan.md", table, ["shall"], need_tests=True)
    table += ("| AC-4: Broken |\n| AC-5 invalid cell | unrecognised layout |\n"
              "- AC-2: When closed, the app shall stop\n"
              "## Notes\n| AC-6: Not an acceptance row |\n")
    findings = "\n".join(mod.criteria_findings("plan.md", table, ["shall"], need_tests=True))
    assert "AC-4 has 0" in findings and "AC-4 names no planned test" in findings
    assert "AC-2 is named twice" in findings and "AC-5" in findings
    assert all(f"AC-{n}" not in findings for n in (3, 6, 9))


def test_289_keyed_and_keyless_rows_keep_later_ids_at_attest(monkeypatch):
    from _helpers import TEMPLATE_SCRIPTS

    monkeypatch.syspath_prepend(str(TEMPLATE_SCRIPTS))
    import attest_evidence as mod
    text = ("## Acceptance criteria\n| Criterion | Requirement |\n| --- | --- |\n"
            "| AC-1 | When asked, the app shall answer (see AC-9). |\n"
            "| Notes | AC-8 is a citation here. |\n")
    assert mod.required_criteria(text, "") == {"1", "8", "9"}


def _main_required_criteria(ev, plan, spec):
    """Main (772ee489)'s full-text _named_criteria and _criteria, without a registry or seal."""
    plan, spec = (ev._registry_refs_blanked(ev._EXAMPLE_SPAN.sub(" ", t)) for t in (plan, spec))
    spec, cited_in_spec = ev._cited_elsewhere(spec, declared_in=plan)
    in_spec = {ev.ac_key(m) for m in ev.AC_ID.finditer(spec)}
    plan, cited = ev._cited_elsewhere(plan)
    cited |= cited_in_spec
    bare = {ev.ac_key(m) for m in ev._BARE_MENTION.finditer(plan)}
    named = {ev.ac_key(m) for m in ev.AC_ID.finditer(plan)} | in_spec | (cited & bare)
    open_ = ev.held_open(plan)
    spec_strikes = {ev.ac_key(m) for m in ev.STRUCK_LINE.finditer(spec)}
    plan_strikes = {ev.ac_key(m) for m in ev.STRUCK_LINE.finditer(plan)}
    gone = (spec_strikes | (plan_strikes - in_spec)) - open_
    return named - open_ - gone


@pytest.mark.parametrize("body", [
    "| 1 | AC-1: When opened, the app shall load |",
    "| When opened, the app shall load | AC-3 |",
    "- AC-1: When opened, the app shall load\n"
    "| 2 | AC-2: When closed, the app shall stop | tests/a.py::test_close |",
    "| AC-1 | When opened, the app shall load, see AC-4 |",
    "| AC-1 (load) | When opened, the app shall load as AC-5 does |",
    "- AC-1: When opened, the app shall load\n- AC-1: tests/a.py::test_a\n"
    "| AC-1 | tests/a.py::test_a |",
    "- AC-1: When opened, the app shall load\n| AC-1 | tests/a.py::test_a AC-6 |",
    "| AC-1 | When opened, the app shall load | tests/a.py::test_a | AC-7 also |",
    "| **AC-1** | When opened, the app shall load, AC-8 depends |",
    "| AC-1: When opened, the app shall load | tests/a.py::test_a |\n"
    "| AC-9: tests/b.py::test_b | x |",
    "| ~~AC-1~~ | struck — merged into AC-10 |",
    "| AC-1 | tests/test_a.py |\n| AC-2 | When opened, the app shall load |",
    "| AC-1, AC-2 | When opened, the app shall load |",
    "| AC-1 / AC-2 | When opened, the app shall load |",
    "| AC-1–AC-3 | When opened, the app shall load |",
    "| AC-1 | When opened, the app shall load | AC-2: When closed, the app shall stop |",
    "| AC-1 |  | AC-2: When closed, the app shall stop |",
    "| AC-1 | AC-2: When closed, the app shall stop |",
    "| AC-1: When opened, the app shall load | tests/a.py::test_a | AC-2 too |",
    "| AC-1 | When opened, the app shall load; see #42/AC-2 |\n"
    "| AC-3 | When restored, the app shall resume AC-2-Messung |",
])
def test_289_required_table_criteria_never_shrink_main(monkeypatch, body):
    """AC-11: keep main's criteria across the legacy table layouts in both review rounds."""
    from _helpers import TEMPLATE_SCRIPTS

    monkeypatch.syspath_prepend(str(TEMPLATE_SCRIPTS))
    import attest_evidence as ev

    text = "## Acceptance criteria\n\n" + body + "\n"
    for plan, spec in ((text, ""), ("", text), (GOOD + "\n" + text, "")):
        assert ev.required_criteria(plan, spec) >= _main_required_criteria(ev, plan, spec)


@pytest.mark.parametrize(("plan", "expected"), [
    ("| 1 | AC-1: When opened, the app shall load |\n", {"1"}),
    ("- AC-1: When opened, the app shall load.\n\n"
     "| 2 | AC-2: When closed, the app shall stop | tests/test_app.py::test_close |\n", {"1", "2"}),
])
def test_289_keyless_rows_keep_legacy_criteria(monkeypatch, plan, expected):
    from _helpers import TEMPLATE_SCRIPTS

    monkeypatch.syspath_prepend(str(TEMPLATE_SCRIPTS))
    from attest_evidence import required_criteria

    assert required_criteria("## Acceptance criteria\n\n" + plan, "") == expected


@pytest.mark.parametrize("proof", ["`tests/test_app.py::test_open`", "tests/test_app.py"])
def test_289_legacy_proof_table_does_not_duplicate_a_list_requirement(render, tmp_path, proof):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD + "\n## Acceptance criteria\n\n| Id | Proof |\n| --- | --- |\n"
          f"| AC-1 | {proof} |\n")
    result = _run(out, merge=True)
    assert result.returncode == 0, result.stdout


@pytest.mark.parametrize("proof", ["", "\n- AC-1: tests/test_app.py::test_open\n"])
def test_289_labelled_key_preserves_legacy_plan_pass(render, tmp_path, proof):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, "# Plan\n\ntier: 2\nissue: #7\n\n## Acceptance criteria\n\n"
          "| Id | Requirement |\n| --- | --- |\n"
          "| AC-1 (load) | When opened, the app shall load |\n" + proof)
    result = _run(out, merge=True)
    assert result.returncode == 0, result.stdout


def test_289_legacy_list_requirement_still_owes_its_planned_test(render, tmp_path):
    out = _repo(render(tmp_path, {"project_name": "demo"}))
    _plan(out, GOOD.split("\n- AC-1: `")[0] + "\n\n## Acceptance criteria\n\n"
          "| Id | Proof |\n| --- | --- |\n| AC-1 | tests/test_editor.py |\n")
    result = _run(out, merge=True)
    assert result.returncode == 1 and "AC-1 names no planned test" in result.stdout, result.stdout


def test_289_mixed_list_and_table_declarations_cannot_hide_a_requirement(monkeypatch):
    from _helpers import TEMPLATE_SCRIPTS

    monkeypatch.syspath_prepend(str(TEMPLATE_SCRIPTS))
    from attest_evidence import required_criteria
    from check_plan_structure import criteria_findings

    plan = ("## Acceptance criteria\n\n- AC-1: When opened, the app shall load.\n\n"
            "| Id | Requirement |\n| --- | --- |\n| ~~AC-1~~ | struck — obsolete |\n")
    findings = criteria_findings("plan.md", plan, ["shall"], need_tests=True)
    assert any("AC-1 is named twice" in finding for finding in findings)
    assert required_criteria(plan, "") == {"1"}


# --- plan facts (U8.3, AC-18): anchors against `Base:`, named assumptions, open decisions ---

def _cps():
    from _helpers import TEMPLATE_SCRIPTS
    sys.path.insert(0, str(TEMPLATE_SCRIPTS))
    import check_plan_structure
    return check_plan_structure


def _facts_repo(tmp_path):
    root = tmp_path / "facts"
    root.mkdir()
    _git(root, "init", "-q", "-b", "main")
    (root / "src").mkdir()
    (root / "src/app.py").write_text("".join(f"x{n} = {n}\n" for n in range(1, 11)))
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "base")
    sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    return root, sha


def _facts_plan(sha, current, rest=""):
    return f"# Plan\n\nBase: main at `{sha[:12]}`\n\n## Current state\n\n{current}\n## Tasks\n\n{rest}"


def test_plan_facts_anchors_read_the_base_line_and_their_range_endpoints(tmp_path):
    cps = _cps()
    root, sha = _facts_repo(tmp_path)
    good = cps.plan_facts(root, "p.md", _facts_plan(sha, "- `src/app.py:3` and `src/app.py:1–10` and `src/app.py:2-4`\n"))
    assert good == cps.Facts("checked", [], []), good
    bad = cps.plan_facts(root, "p.md", _facts_plan(sha, "- `src/app.py:9–11`\n- `src/gone.py:1`\n- `src/app.py:0`\n"))
    assert bad.verdict == "failed" and len(bad.findings) == 3, bad
    assert "outside the 10 lines" in bad.findings[0] and "does not exist" in bad.findings[1], bad


def test_plan_facts_an_anchor_outside_current_state_is_not_read(tmp_path):
    cps = _cps()
    root, sha = _facts_repo(tmp_path)
    plan = _facts_plan(sha, "- `src/app.py:3`\n", rest="- [ ] **T1 · new** writes `src/new.py:40`\n")
    assert cps.plan_facts(root, "p.md", plan).findings == []


def test_plan_facts_a_missing_base_is_a_signal_and_an_unknown_base_fails(tmp_path):
    cps = _cps()
    root, sha = _facts_repo(tmp_path)
    none = cps.plan_facts(root, "p.md", "# Plan\n\n## Current state\n\n- `src/app.py:99`\n")
    assert none.verdict == "unchecked" and not none.findings and "no `Base:` line" in none.signals[0], none
    unknown = cps.plan_facts(root, "p.md", _facts_plan("f" * 40, "- `src/app.py:1`\n"))
    assert unknown.verdict == "failed" and "no commit" in unknown.findings[0], unknown
    other = cps.plan_facts(root, "p.md", _facts_plan(sha, "- `src/app.py:1`\n"), admission="0" * 40)
    assert other.verdict == "failed" and "plan admission compares against" in other.findings[0], other


def test_plan_facts_an_assumption_names_its_spike_or_decision(tmp_path):
    cps = _cps()
    root, sha = _facts_repo(tmp_path)
    plan = _facts_plan(sha, "- `src/app.py:1`\n- [assumption] the cache is cold\n"
                            "- [assumption] the cache is warm — spike T3\n"
                            "- [assumption] one writer — DECISION 2026-12-01 dev-process\n",
                       "- [ ] **T3 · spike** measure the cache\n\n## Decisions\n\n"
                       "- DECISION 2026-12-01 dev-process: one writer holds the lock.\n")
    found = cps.plan_facts(root, "p.md", plan)
    assert found.verdict == "failed" and len(found.findings) == 1 and "p.md:8" in found.findings[0], found


def test_plan_facts_r3_an_assumption_names_a_declared_spike_or_a_recorded_decision(tmp_path):
    """Code review r3, finding 7: the word "spike" or "decide" names nothing; an
    undeclared task id and an unrecorded DECISION date name nothing either."""
    cps = _cps()
    root, sha = _facts_repo(tmp_path)
    plan = _facts_plan(sha, "- `src/app.py:1`\n"
                            "- [assumption] We should decide in a spike someday\n"
                            "- [assumption] the cache is warm — spike T9\n"
                            "- [assumption] one writer — DECISION 2026-11-30 dev-process\n",
                       "- [ ] **T3 · spike** measure the cache\n\n## Decisions\n\n"
                       "- DECISION 2026-12-01 dev-process: one writer holds the lock.\n")
    found = cps.plan_facts(root, "p.md", plan)
    assert found.verdict == "failed" and [f.split(":")[1] for f in found.findings] == ["8", "9", "10"], found


def test_plan_facts_r3_an_extensionless_repo_anchor_is_read(tmp_path):
    """Code review r3, finding 7: `Makefile:99999` and `bin/run:3` are anchors."""
    cps = _cps()
    root, sha = _facts_repo(tmp_path)
    (root / "Makefile").write_text("all:\n\ttrue\n")
    (root / "bin").mkdir()
    (root / "bin/run").write_text("a\nb\n")
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "more")
    sha = subprocess.run(["git", "-C", str(root), "rev-parse", "HEAD"], capture_output=True, text=True).stdout.strip()
    good = cps.plan_facts(root, "p.md", _facts_plan(sha, "- `Makefile:2` and `bin/run:1–2`\n"))
    assert good == cps.Facts("checked", [], []), good
    bad = cps.plan_facts(root, "p.md", _facts_plan(sha, "- `Makefile:99999`\n- `bin/run:3`\n"))
    assert bad.verdict == "failed" and len(bad.findings) == 2, bad


ANCHORED = ("# Plan\n\ntier: 2\nissue: #7\n\nBase: main at `{sha}`\n\n## Current state\n\n"
            "- `scripts/process/nowhere.py:4`\n\n## Decisions\n\n"
            "- AC-1: When the user saves, the editor shall keep the cursor.\n"
            "- AC-1: `tests/test_editor.py::test_cursor_kept`\n")


@pytest.mark.parametrize("armed", [False, True])
def test_plan_facts_are_a_shadow_note_unless_armed(render, tmp_path, armed):
    out = _repo(render(tmp_path, {"project_name": "demo"}), {"plan_quality": {"plan_facts": armed}})
    sha = subprocess.run(["git", "-C", str(out), "rev-parse", "main"], capture_output=True, text=True).stdout.strip()
    _plan(out, ANCHORED.format(sha=sha))
    r = _run(out)
    assert "nowhere.py does not exist" in r.stdout + r.stderr, r.stdout + r.stderr
    if armed:
        assert r.returncode == 1, r.stdout + r.stderr
    else:
        assert r.returncode == 0 and "plan-facts (shadow)" in r.stdout + r.stderr, r.stdout + r.stderr


def test_plan_facts_r3_a_legacy_checks_key_is_ignored_as_before(render, tmp_path):
    """Code review r3, finding 1: an upgraded project's own `checks` value, whatever it
    holds, neither breaks the legacy gate nor arms a U8 check."""
    out = _repo(render(tmp_path, {"project_name": "demo"}),
                {"checks": {"plan_facts": True, "anything": [1, 2]}})
    sha = subprocess.run(["git", "-C", str(out), "rev-parse", "main"], capture_output=True, text=True).stdout.strip()
    _plan(out, ANCHORED.format(sha=sha))
    r = _run(out)
    assert r.returncode == 0 and "plan-facts (shadow)" in r.stdout + r.stderr, r.stdout + r.stderr
    _plan(out, GOOD.replace("shall keep", "keeps"))
    r = _run(out)
    assert r.returncode == 1 and "AC-1 has 0 ×" in r.stdout, r.stdout  # the legacy gate itself still runs


def test_plan_facts_r3_an_invalid_plan_quality_block_is_a_shadow_note(render, tmp_path):
    """Code review r3, finding 1: an invalid U8 block leaves the legacy gate as it was;
    the U8 checks stay in shadow with a visible note."""
    out = _repo(render(tmp_path, {"project_name": "demo"}), {"plan_quality": {"plan_fact": True}})
    sha = subprocess.run(["git", "-C", str(out), "rev-parse", "main"], capture_output=True, text=True).stdout.strip()
    _plan(out, ANCHORED.format(sha=sha))
    r = _run(out)
    assert r.returncode == 0 and "plan_quality must be an object" in r.stdout + r.stderr, r.stdout + r.stderr
    assert "plan-facts (shadow)" in r.stdout + r.stderr, r.stdout + r.stderr


def test_plan_facts_r3_the_policy_is_read_at_the_integration_target_not_a_stale_local_main(tmp_path):
    """Code review r3, finding 5: armed on origin/main, the local main behind — armed."""
    cps = _cps()
    origin = tmp_path / "origin"
    origin.mkdir()
    _git(origin, "init", "-q", "-b", "main")
    _git(origin, "commit", "-q", "--allow-empty", "-m", "base")
    clone = tmp_path / "clone"
    _git(tmp_path, "clone", "-q", str(origin), str(clone))
    (origin / "docs/process").mkdir(parents=True)
    (origin / "docs/process/plan-structure.local.json").write_text(json.dumps({"plan_quality": {"ac_base": True}}))
    _git(origin, "add", "-A")
    _git(origin, "commit", "-qm", "arm")
    _git(clone, "fetch", "-q", "origin")
    assert cps.check_armed(clone, "ac_base")[0] is True
    assert cps.check_armed(clone, "fix_check")[0] is False


@pytest.mark.parametrize("who", ["owner", "dev-process"])
@pytest.mark.parametrize("armed", [False, True])
def test_plan_facts_an_open_decision_stops_planned(render, tmp_path, who, armed):
    """Owner and non-owner questions alike: armed, `report.py planned` refuses; shadow, a note."""
    out = _repo(render(tmp_path, {"project_name": "demo"}), {"plan_quality": {"plan_facts": armed}})
    _git(out, "checkout", "-qb", "7-editor")
    _plan(out, GOOD + f"\n- DECISION NEEDED 2026-12-09 {who}: Which order does the list use?\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "plan")
    env = {k: v for k, v in os.environ.items() if k != "PROCESS_WORKER"}
    r = subprocess.run([sys.executable, str(out / "scripts/process/report.py"), "planned", "--issue", "7"],
                       cwd=out, capture_output=True, text=True, env=env)
    if armed:
        assert r.returncode == 2 and "refusing `planned`" in r.stderr and "Which order" in r.stderr, r.stderr
    else:
        assert r.returncode == 0 and "plan facts, shadow" in r.stderr, r.stderr


def test_plan_facts_r2_planned_for_another_checkouts_worker_reads_that_branch(render, tmp_path):
    """Code review r2, finding 6: `report.py planned --worker <branch>` run from a checkout
    on another branch reads the worker's plans at `refs/heads/<worker>`; armed, the open
    decision there refuses."""
    out = _repo(render(tmp_path, {"project_name": "demo"}), {"plan_quality": {"plan_facts": True}})
    _git(out, "checkout", "-qb", "7-editor")
    _plan(out, GOOD + "\n- DECISION NEEDED 2026-12-09 owner: Which order does the list use?\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "plan")
    _git(out, "checkout", "-q", "feature")
    env = {k: v for k, v in os.environ.items() if k != "PROCESS_WORKER"}
    script = str(out / "scripts/process/report.py")
    r = subprocess.run([sys.executable, script, "planned", "--issue", "7", "--worker", "7-editor"],
                       cwd=out, capture_output=True, text=True, env=env)
    assert r.returncode == 2 and "Which order" in r.stderr, r.stderr


def test_plan_facts_r2_the_maintainer_facts_route_compares_the_base_with_its_pinned_commit(tmp_path):
    """Code review r2, finding 10: a `Base:` that is valid but not the comparison commit
    fails the maintainer route; the matching one passes."""
    root, sha = _facts_repo(tmp_path)
    (root / "docs").mkdir()
    (root / "docs/plan.md").write_text(_facts_plan(sha, "- `src/app.py:3`\n"))
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "plan")
    tool = [sys.executable, str(Path(__file__).resolve().parents[1] / "tools/plan_quality.py"), "facts",
            str(root / "docs/plan.md"), "--root", str(root)]
    same = subprocess.run([*tool, "--base", sha], capture_output=True, text=True)
    stale = subprocess.run([*tool, "--base", "HEAD"], capture_output=True, text=True)
    assert same.returncode == 0, same.stdout + same.stderr
    assert stale.returncode == 1 and "plan admission compares against" in stale.stdout, stale.stdout


def test_plan_facts_r3v_a_malformed_sibling_flag_never_disarms_an_armed_check(tmp_path):
    """Verify r3, new finding a: `ac_base: true` stays armed beside a malformed
    `plan_facts`; only the malformed flag is shadow, with a note."""
    cps = _cps()
    root, _sha = _facts_repo(tmp_path)
    (root / "docs/process").mkdir(parents=True)
    (root / "docs/process/plan-structure.local.json").write_text(
        json.dumps({"plan_quality": {"ac_base": True, "plan_facts": "yes"}}))
    _git(root, "add", "-A")
    _git(root, "commit", "-qm", "policy")
    assert cps.check_armed(root, "ac_base")[0] is True
    armed, note = cps.check_armed(root, "plan_facts")
    assert armed is False and "plan_facts malformed" in note, note
