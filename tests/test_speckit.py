"""speckit module (standard, default-on): Spec Kit as the Tier 2+
specification path — rendered overrides, constitution pointer with gate
guard, deterministic test-task floor, clarification on specs/, publish-and-
prune merge ritual."""
import json
import subprocess
import sys

import pytest

CONST = ".specify/memory/constitution.md"
OVR = ".specify/templates/overrides"


def _render(render, tmp_path, on=True):
    return render(tmp_path, {"project_name": "d", "modules": {"speckit": on}})


def _gate(out):
    return subprocess.run(
        [sys.executable, str(out / "scripts/process/check_speckit.py"), "."],
        cwd=out, capture_output=True, text=True)


def _clar(out):
    return subprocess.run(
        [sys.executable, str(out / "scripts/process/check_clarification.py"), "."],
        cwd=out, capture_output=True, text=True)


def test_module_renders_overrides_and_pointer(render, tmp_path):
    out = _render(render, tmp_path)
    spec_ovr = (out / OVR / "spec-template.md").read_text()
    tasks_ovr = (out / OVR / "tasks-template.md").read_text()
    const = (out / CONST).read_text()
    # EARS + DoR twins in the spec override (one acceptance grammar)
    assert "EARS" in spec_ovr and "shall" in spec_ovr
    assert "invalidation/cleanup" in spec_ovr
    assert "Success Criteria" in spec_ovr and "SC-001" in spec_ovr
    # the upstream "tests optional" stance is inverted
    assert "Tests are MANDATORY" in tasks_ovr
    assert "Checkpoint" in tasks_ovr
    # constitution is a pointer, never authored principles
    assert "DEV-PROCESS-CONSTITUTION-POINTER" in const
    assert "mandatory-rules.md" in const
    assert "Do NOT run `/speckit-constitution`" in const


def test_module_off_renders_nothing(render, tmp_path):
    out = _render(render, tmp_path, on=False)
    assert not (out / ".specify").exists()
    assert not (out / "scripts/process/check_speckit.py").exists()
    assert not (out / "scripts/process/publish_and_prune.py").exists()


def test_gate_soft_before_init_is_impossible_here(render, tmp_path):
    # the module renders .specify/ itself (pointer + overrides), so the gate
    # always has the pointer to verify on a fresh render — and passes
    out = _render(render, tmp_path)
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr


def test_gate_fails_when_pointer_replaced(render, tmp_path):
    # someone ran /speckit-constitution: generated principles replace the
    # pointer — a second truth beside the gated one
    out = _render(render, tmp_path)
    (out / CONST).write_text("# My Constitution\n\n## Principles\nI. Be nice.\n")
    r = _gate(out)
    assert r.returncode == 1
    assert "pointer marker missing" in r.stdout


def test_gate_fails_story_phase_without_test_task(render, tmp_path):
    out = _render(render, tmp_path)
    d = out / "specs/001-widget"
    d.mkdir(parents=True)
    (d / "tasks.md").write_text(
        "# Tasks\n\n## Phase 3: User Story 1 — widget (P1)\n\n"
        "- [ ] T001 [US1] Implement widget in src/widget.py\n")
    r = _gate(out)
    assert r.returncode == 1
    assert "no task that references a test" in r.stdout and "rule 5" in r.stdout
    # the message teaches /plan's grain, not a separate test task
    assert "one task per behaviour" in r.stdout and "red → green" in r.stdout


def test_gate_passes_combined_behaviour_task(render, tmp_path):
    # /plan's grain: one task = one behaviour, test AND implementation —
    # the test reference inside the combined task satisfies the floor
    out = _render(render, tmp_path)
    d = out / "specs/001-widget"
    d.mkdir(parents=True)
    (d / "tasks.md").write_text(
        "# Tasks\n\n## Phase 3: User Story 1 — widget (P1)\n\n"
        "- [ ] T001 [US1] AC-1 widget saves: test in tests/test_widget.py "
        "(red) → implement in src/widget.py (green)\n"
        "\n## Phase 4: User Story 2 — export (P2)\n\n"
        "- [ ] T002 [US2] AC-3 export csv: implement in src/export.py\n")
    r = _gate(out)
    # US1 (combined, with test) passes; US2 (no test reference) still fails
    assert r.returncode == 1
    assert "User Story 2" in r.stdout and "User Story 1" not in r.stdout
    (d / "tasks.md").write_text(
        "# Tasks\n\n## Phase 3: User Story 1 — widget (P1)\n\n"
        "- [ ] T001 [US1] AC-1 widget saves: test in tests/test_widget.py "
        "(red) → implement in src/widget.py (green)\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_tasks_template_teaches_one_task_per_behaviour(render, tmp_path):
    out = _render(render, tmp_path)
    tasks_ovr = (out / OVR / "tasks-template.md").read_text()
    assert "One task = one behaviour, test AND implementation" in tasks_ovr
    assert "(red) → implement in src/… (green)" in tasks_ovr
    assert "Test: failing test(s)" not in tasks_ovr  # the split example is gone
    # one example asserts a refusal path, with its test and files named
    assert ("test `test_expired_invite_is_refused` in tests/test_invites.py asserts the error"
            in tasks_ovr)
    assert "One atomic commit per task" not in tasks_ovr  # test + impl may be two commits (/plan)
    plan = (out / ".claude/commands/plan.md").read_text()
    assert "one task = one behaviour, test and implementation" in plan.lower()  # same rule, one source



def test_parallel_marker_has_one_owner_with_both_examples(render, tmp_path):
    out = _render(render, tmp_path)
    plan = " ".join((out / ".claude/commands/plan.md").read_text().split())
    # disjoint files alone are not enough (T3: one sentence carries both conditions)
    assert "Mark `[P]` only for tasks with disjoint files and a fixed shared contract" in plan
    assert "the file format is still open — no `[P]`" in plan  # unsettled contract
    assert "no shared port — `[P]`" in plan  # fixed contract, conflict-free resources
    execute = (out / ".claude/commands/execute.md").read_text()
    tasks_ovr = (out / OVR / "tasks-template.md").read_text()
    for consumer in (execute, tasks_ovr):
        assert "(different files, no dependencies)" not in consumer
        assert "disjoint files and a fixed shared contract" in " ".join(consumer.split())
    # the non-speckit plan command carries the task grain and the [P] pointer too
    plain = " ".join((_render(render, tmp_path / "off", on=False)
                      / ".claude/commands/plan.md").read_text().split())
    assert "One task = one behaviour" in plain
    assert "disjoint files and a fixed shared contract" in plain

def test_gate_passes_story_phase_with_test_task(render, tmp_path):
    # an existing split-style tasks.md (test task, then implement task) stays
    # compatible — the floor is the test reference, not the shape
    out = _render(render, tmp_path)
    d = out / "specs/001-widget"
    d.mkdir(parents=True)
    (d / "tasks.md").write_text(
        "# Tasks\n\n## Phase 3: User Story 1 — widget (P1)\n\n"
        "- [ ] T001 [US1] Test: failing test for AC-1 in tests/test_widget.py\n"
        "- [ ] T002 [US1] Implement widget in src/widget.py\n"
        "\n## Final phase: Polish\n\n- [ ] T003 Update docs\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    # unchecked tasks are the deterministic completeness signal (converge diet)
    assert "unchecked task(s)" in r.stdout


def test_clarification_marker_in_spec_is_note_in_plan_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    d = out / "specs/001-widget"
    d.mkdir(parents=True)
    (d / "spec.md").write_text("# Spec\n\n[NEEDS CLARIFICATION: which auth?]\n")
    r = _clar(out)
    assert r.returncode == 0, r.stdout
    assert "speckit-clarify" in r.stdout  # visible note
    (d / "plan.md").write_text("# Plan\n\n[NEEDS CLARIFICATION: which auth?]\n")
    r = _clar(out)
    assert r.returncode == 1
    assert "unclarified spec" in r.stdout


def test_commands_repointed_when_module_on(render, tmp_path):
    out = _render(render, tmp_path)
    brainstorm = (out / ".claude/commands/brainstorm.md").read_text()
    plan = (out / ".claude/commands/plan.md").read_text()
    assert "speckit-specify" in brainstorm and "speckit-clarify" in brainstorm
    assert "tier first" in brainstorm  # kernel duty travels into the wrapper
    assert "speckit-plan" in plan and "speckit-tasks" in plan
    assert "tier: N" in plan and "issue: <ref>" in plan
    # replacement, not parallel operation: the old design-template path is gone
    assert "design-template.md" not in brainstorm


def test_commands_keep_fallback_when_module_off(render, tmp_path):
    out = _render(render, tmp_path, on=False)
    brainstorm = (out / ".claude/commands/brainstorm.md").read_text()
    assert "design-template.md" in brainstorm
    assert "speckit" not in brainstorm


def test_module_doc_pins_version_and_exit_scenario(render, tmp_path):
    out = _render(render, tmp_path)
    doc = (out / "docs/process/modules/speckit.md").read_text()
    assert "specify-cli==" in doc  # pinned, vendored dependency
    assert "speckit-implement" in doc  # excluded skills named
    assert "Exit scenario" in doc and "freeze the pin" in doc
    # v2.94 D1: analyze and converge are no Tier 3 steps any more — optional, as checklist
    flat = " ".join(doc.split())
    assert "`/speckit-converge` (a full LLM pass" in flat and "optional, on demand, like `-checklist`" in flat
    assert "publish_and_prune.py" in doc
    assert "feature.json" in doc  # gitignored per-checkout state


def test_analyze_and_converge_are_optional_at_every_tier(render, tmp_path):
    """v2.94 D1: no incident stands behind the two Tier 3 steps and no gate enforced them;
    every text calls them optional, on demand, like `-checklist` — the commands stay."""
    out = render(tmp_path, {"project_name": "demo", "modules": {"speckit": True},
                            "harnesses": {"claude": True, "copilot": True}})
    texts = {rel: " ".join((out / rel).read_text().split()) for rel in (
        "docs/process/modules/speckit.md", ".claude/commands/plan.md",
        ".github/prompts/plan.prompt.md", "docs/process/workflow.md")}
    for rel, text in texts.items():
        assert "optional, on demand, like `-checklist`" in text, rel
        for stale in ("mandatory Tier 3", "reserved for **Tier 3**", "at plan exit for Tier 3",
                      "at plan exit for **Tier 3"):
            assert stale not in text, (rel, stale)
    gate = (out / "scripts/process/check_speckit.py").read_text()
    assert "for\n    Tier 2;" not in gate and "optional, on demand" in " ".join(gate.split())


def test_publish_and_prune_refuses_without_issue_or_sc_accounting(render, tmp_path):
    out = _render(render, tmp_path)
    d = out / "specs/001-widget"
    d.mkdir(parents=True)
    (d / "spec.md").write_text("# Spec\n\n- SC-001: users finish in 2 min\n")
    (d / "plan.md").write_text("# Plan\n\ntier: 2\n")
    r = subprocess.run(
        [sys.executable, str(out / "scripts/process/publish_and_prune.py"), "001-widget"],
        cwd=out, capture_output=True, text=True)
    assert r.returncode == 1
    assert "no issue: ref" in r.stderr
    assert (d / "spec.md").is_file()  # nothing pruned on refusal
    (d / "plan.md").write_text("# Plan\n\ntier: 2\nissue: #7\n")
    r = subprocess.run(
        [sys.executable, str(out / "scripts/process/publish_and_prune.py"), "001-widget"],
        cwd=out, capture_output=True, text=True)
    assert r.returncode == 1
    assert "SC-001" in r.stderr  # unaccounted SC blocks the prune
    assert (d / "spec.md").is_file()


def test_gate_runner_lists_speckit(render, tmp_path):
    out = _render(render, tmp_path)
    r = subprocess.run(
        [sys.executable, str(out / "scripts/process/gate_runner.py"), "--list"],
        cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "speckit" in r.stdout.splitlines()


def test_workflow_phases_point_to_speckit(render, tmp_path):
    out = _render(render, tmp_path)
    text = (out / "docs/process/workflow.md").read_text()
    assert "speckit-specify" in text and "speckit-tasks" in text
    out2 = _render(render, tmp_path / "off", on=False)
    assert "speckit" not in (out2 / "docs/process/workflow.md").read_text()


# --- spec-before-plan: active Tier 2+ plans point at their spec or say why not ---

def _plan(out, name, body):
    d = out / ".process-work/plans"
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(body, encoding="utf-8")


def test_gate_fails_tier2_plan_without_spec_ref(render, tmp_path):
    out = _render(render, tmp_path)
    _plan(out, "2026-08-07-thing.md", "# Plan\n\ntier: 2\nissue: #1\n\nSteps.\n")
    r = _gate(out)
    assert r.returncode == 1
    assert "spec-waived" in r.stdout and "specs/" in r.stdout


def test_gate_passes_plan_with_spec_ref_or_waiver(render, tmp_path):
    out = _render(render, tmp_path)
    _plan(out, "2026-08-07-a.md", "tier: 2\n\nBuilt from specs/001-widget/.\n")
    _plan(out, "2026-08-07-b.md", "tier: 3\nspec-waived: hotfix, no feature scope\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_gate_ignores_tier1_designs_and_fenced_quotes(render, tmp_path):
    out = _render(render, tmp_path)
    _plan(out, "2026-08-07-small.md", "tier: 1\n")
    _plan(out, "design-2026-08-07-idea.md", "tier: 3\n")
    _plan(out, "2026-08-07-doc.md", "```\ntier: 2\n```\nNo declaration here.\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_stage_publish_needs_issue_ref_and_prunes_nothing(render, tmp_path):
    out = _render(render, tmp_path)
    d = out / "specs/003-widget"
    d.mkdir(parents=True)
    (d / "spec.md").write_text("# Feature\n\nStories.\n")
    r = subprocess.run(
        [sys.executable, str(out / "scripts/process/publish_and_prune.py"),
         "--stage", "003-widget"], cwd=out, capture_output=True, text=True)
    assert r.returncode == 1
    assert "issue-before-spec" in r.stderr
    assert (d / "spec.md").is_file()  # --stage never prunes, even on failure


# --- v2.9.3: publish goes REST when GraphQL throttles; deny-list before posting

def _fake_gh(tmp_path, *, comment_fails=True, keeps_posts=True, seeded=()):
    """A gh stub: `issue comment` fails (GraphQL secondary limit) or posts, `api … -f body=`
    posts; a post lands in the issue's comments unless `keeps_posts` is off (a post GitHub
    lost); `api --paginate …/comments` lists them, after the `seeded` bodies. Every call is
    appended to gh.log."""
    binpath = tmp_path / "bin"
    binpath.mkdir(exist_ok=True)
    log = tmp_path / "gh.log"
    store = tmp_path / "gh-comments.json"
    store.write_text(json.dumps(list(seeded)))
    script = binpath / "gh"
    script.write_text(f"""#!{sys.executable}
import json, sys
a = sys.argv[1:]
open({str(log)!r}, "a").write(" ".join(a) + "\\n")
store = {str(store)!r}
def post(body):
    if {keeps_posts!r}:
        bodies = json.load(open(store)); bodies.append(body); json.dump(bodies, open(store, "w"))
if a[:2] == ["issue", "comment"]:
    if {comment_fails!r}:
        sys.stderr.write("GraphQL: secondary rate limit\\n"); sys.exit(1)
    post(a[a.index("--body") + 1])
elif a[:2] == ["api", "--paginate"]:
    print(json.dumps([{{"body": b}} for b in json.load(open(store))]))
elif a[:1] == ["api"] and "-f" in a:
    post(a[a.index("-f") + 1].split("=", 1)[1])
""")
    script.chmod(0o755)
    return binpath, log


def _publish_module(out):
    import importlib.util
    sys.path.insert(0, str(out / "scripts/process"))
    spec = importlib.util.spec_from_file_location("publish_under_test", out / "scripts/process/publish_and_prune.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_a_rerun_does_not_post_a_part_the_issue_already_holds(render, tmp_path):
    """#343: a tidy run whose result was not pushed, then another run, posted every spec file
    a second time. A part whose body the issue already holds is skipped and counts as
    published."""
    out = _render(render, tmp_path)
    binpath, log = _fake_gh(tmp_path, comment_fails=False)
    m = _publish_module(out)
    gh = str(binpath / "gh")
    assert m._post_comment(gh, "12", "004-widget/plan.md", "the plan\n")
    assert m._post_comment(gh, "12", "004-widget/plan.md", "the plan\n")
    assert log.read_text().count("issue comment 12") == 1
    assert m._post_comment(gh, "12", "004-widget/spec.md", "the spec\n")  # another part posts
    assert log.read_text().count("issue comment 12") == 2


def test_comments_over_several_pages_are_read_without_the_graphql_route(render, tmp_path):
    """`gh api --paginate` prints one JSON array per page, back to back; reading only one
    array fell back to `gh issue view` (GraphQL, the throttled route) on every issue with
    more than one page of comments."""
    out = _render(render, tmp_path)
    binpath = tmp_path / "bin"
    binpath.mkdir()
    (binpath / "gh").write_text(f"""#!{sys.executable}
import sys
if sys.argv[1:3] == ["api", "--paginate"]:
    print('[{{"body": "a"}}]\\n[{{"body": "b"}}]')
else:
    sys.exit(1)
""")
    (binpath / "gh").chmod(0o755)
    assert _publish_module(out)._comment_bodies(str(binpath / "gh"), "12") == ["a", "b"]


def _silent_gh(tmp_path, view_out):
    """A gh stub whose REST comments read exits 0 with empty stdout; `issue view` prints
    `view_out` (exit 0); every call is appended to gh.log."""
    binpath = tmp_path / "bin"
    binpath.mkdir()
    log = tmp_path / "gh.log"
    (binpath / "gh").write_text(f"""#!{sys.executable}
import sys
a = sys.argv[1:]
open({str(log)!r}, "a").write(" ".join(a) + "\\n")
if a[:2] == ["issue", "view"]:
    sys.stdout.write({view_out!r})
""")
    (binpath / "gh").chmod(0o755)
    return str(binpath / "gh"), log


@pytest.mark.parametrize("view_out", ["", "{}", "[]"])
def test_a_comments_read_without_an_inventory_refuses_before_posting(render, tmp_path,
                                                                     view_out):
    """#347: an empty stdout at exit 0 read as an empty inventory, so every part was posted
    and only the verify failed — a double publication on the next run."""
    out = _render(render, tmp_path)
    gh, log = _silent_gh(tmp_path, view_out)
    m = _publish_module(out)
    assert m._comment_bodies(gh, "12") is None
    assert not m._post_comment(gh, "12", "004-widget/plan.md", "the plan\n")
    assert "issue comment" not in log.read_text()


def test_an_issue_without_comments_is_still_an_empty_inventory(render, tmp_path):
    """#347: `{"comments": []}` from `gh issue view` is zero comments, not an unreadable
    read (REST's `[]` is covered by the re-run test above, which starts with none)."""
    out = _render(render, tmp_path)
    gh, _log = _silent_gh(tmp_path, '{"comments": []}\n')
    assert _publish_module(out)._comment_bodies(gh, "12") == []


def test_the_publish_verify_needs_this_runs_parts_not_any_marker(render, tmp_path):
    """#343 AC-4: an older marker comment made a post GitHub never kept read as verified."""
    out = _render(render, tmp_path)
    binpath, _log = _fake_gh(tmp_path, comment_fails=False, keeps_posts=False,
                             seeded=["<!-- publish_and_prune -->\n## 003-old/plan.md\n\nold"])
    m = _publish_module(out)
    assert not m._post_comment(str(binpath / "gh"), "12", "004-widget/plan.md", "the plan\n")


def test_publish_falls_back_to_rest_when_graphql_throttles(render, tmp_path):
    import os
    out = _render(render, tmp_path)
    d = out / "specs/004-widget"
    d.mkdir(parents=True)
    (d / "spec.md").write_text("# Feature\n\nissue: #12\n")
    binpath, log = _fake_gh(tmp_path)
    env = {**os.environ, "PATH": f"{binpath}:{os.environ['PATH']}"}
    r = subprocess.run([sys.executable, str(out / "scripts/process/publish_and_prune.py"),
                        "--stage", "004-widget"], cwd=out, capture_output=True,
                       text=True, env=env)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "retrying via REST" in r.stderr
    calls = log.read_text()
    assert "api repos/{owner}/{repo}/issues/12/comments -f body=" in calls


def test_publish_refuses_on_denylist_hit(render, tmp_path):
    import os
    out = _render(render, tmp_path)
    (out / ".publish-denylist").write_text("# client slugs from the UI-test stubs\nacme-[a-z]+\n")
    d = out / "specs/005-widget"
    d.mkdir(parents=True)
    (d / "spec.md").write_text("# Feature\n\nissue: #12\n\nsee client acme-berlin\n")
    binpath, log = _fake_gh(tmp_path, comment_fails=False)
    env = {**os.environ, "PATH": f"{binpath}:{os.environ['PATH']}"}
    r = subprocess.run([sys.executable, str(out / "scripts/process/publish_and_prune.py"),
                        "--stage", "005-widget"], cwd=out, capture_output=True,
                       text=True, env=env)
    assert r.returncode == 1
    assert "REFUSED" in r.stderr and "line 5" in r.stderr and "acme-" in r.stderr
    assert not log.exists()  # nothing was posted


# --- Kenni #2382: the prune never deletes what tracked code still uses, nor uncommitted work

def _probe_repo(render, tmp_path, test_body):
    import os
    out = _render(render, tmp_path)
    d = out / "specs/013-probe"
    (d / "probes").mkdir(parents=True)
    (d / "spec.md").write_text("# Spec\n")
    (d / "plan.md").write_text("# Plan\n\nissue: #13\n")
    (d / "tasks.md").write_text("- [x] T001 done\n")
    (d / "probes/egress_probe.py").write_text("OK = True\n")
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_x.py").write_text(test_body)
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"),
                 ("config", "user.name", "t"), ("add", "-A"), ("commit", "-q", "-m", "base")):
        subprocess.run(["git", *args], cwd=out, check=True, capture_output=True)
    binpath, log = _fake_gh(tmp_path, comment_fails=False)
    env = {**os.environ, "PATH": f"{binpath}:{os.environ['PATH']}"}
    prune = [sys.executable, str(out / "scripts/process/publish_and_prune.py"), "013-probe"]
    return out, d, log, lambda: subprocess.run(prune, cwd=out, capture_output=True,
                                               text=True, env=env)


IMPORTS_PROBE = ("import sys\nfrom pathlib import Path\n"
                 "sys.path.insert(0, str(Path(__file__).parents[1] / 'specs/013-probe/probes'))\n"
                 "import egress_probe\n")


def test_prune_refuses_a_spec_dir_whose_probe_a_tracked_test_imports(render, tmp_path):
    out, d, log, prune = _probe_repo(render, tmp_path, IMPORTS_PROBE)
    r = prune()
    assert r.returncode == 1, r.stdout + r.stderr
    assert "tests/test_x.py:3" in r.stderr and "specs/013-probe/probes/" in r.stderr
    assert (d / "probes/egress_probe.py").is_file() and not log.exists()


@pytest.mark.parametrize("line", ["p = 'specs/013-probe/probes/egress_probe.py'\n",
                                  "from probes.egress_probe import OK\n"])
def test_prune_names_a_file_reference_by_path_or_module(render, tmp_path, line):
    out, d, log, prune = _probe_repo(render, tmp_path, "import os\n" + line)
    r = prune()
    assert r.returncode == 1
    assert "specs/013-probe/probes/egress_probe.py (referenced at tests/test_x.py:2)" in r.stderr
    assert d.is_dir()


@pytest.mark.parametrize("rel,body,named", [
    ("tests/test_y.py", "from pathlib import Path\nP = Path('specs') / '013-probe' / 'probes'\n",
     "specs/013-probe/ (referenced at tests/test_y.py:2, names '013-probe')"),
    ("tests/test_y.py", "from pathlib import Path\nP = Path('specs', '013-probe', 'probes')\n",
     "specs/013-probe/ (referenced at tests/test_y.py:2, names '013-probe')"),
    ("tests/test_y.py", "import importlib\nM = importlib.import_module('egress_probe')\n",
     "specs/013-probe/probes/egress_probe.py (referenced at tests/test_y.py:2, names 'egress_probe')"),
    ("tests/conftest.py", "import os\npytest_plugins = ['egress_probe']\n",
     "specs/013-probe/probes/egress_probe.py (referenced at tests/conftest.py:2, names 'egress_probe')"),
    ("tests/test_y.py", "import glob\nP = glob.glob('specs/*/probes/*.py')\n",
     "(referenced at tests/test_y.py:2, glob specs/*/probes/*.py)"),
    ("Makefile", "probe:\n\tPYTHONPATH=specs/$(F)/probes pytest\n",
     "specs/013-probe/probes/ (referenced at Makefile:2, glob specs/$(F)/probes)"),
])
def test_prune_refuses_a_reference_by_name_stem_or_glob(render, tmp_path, rel, body, named):
    """Refute of #2382: a reference that spells no path still uses the directory."""
    out, d, log, prune = _probe_repo(render, tmp_path, "def test_x():\n    assert True\n")
    (out / rel).write_text(body)
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-qm", "referrer"], cwd=out, check=True)
    r = prune()
    assert r.returncode == 1 and named in r.stderr, r.stderr
    assert (d / "probes/egress_probe.py").is_file() and not log.exists()


@pytest.mark.parametrize("rel,body,refused", [
    (".github/workflows/ci.yml", "on:\n  push:\n    paths-ignore: [\"specs/**\"]\n", False),
    (".gitattributes", "specs/* linguist-documentation\nspecs/**/* -diff\n", False),
    (".github/workflows/ci.yml", "jobs:\n  main:\n    runs-on: ubuntu-latest\n", False),
    ("tests/test_y.py", "import os\nimport main\n", True),
])
def test_wholesale_globs_and_bare_words_are_no_reference(render, tmp_path, rel, body, refused):
    """Refute round 2: `specs/**` in a workflow and the word `main` in YAML refused every prune."""
    out, d, log, prune = _probe_repo(render, tmp_path, "def test_x():\n    assert True\n")
    (d / "contracts").mkdir()
    (d / "contracts/api.json").write_text("{}\n")
    (d / "probes/main.py").write_text("OK = True\n")
    (out / rel).parent.mkdir(parents=True, exist_ok=True)
    (out / rel).write_text(body)
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-qm", "referrer"], cwd=out, check=True)
    r = prune()
    if refused:
        assert r.returncode == 1 and "probes/main.py (referenced at tests/test_y.py:2" in r.stderr, r.stderr
        assert d.is_dir()
    else:
        assert r.returncode == 0 and not d.exists(), r.stdout + r.stderr


def test_prune_of_an_unreferenced_spec_dir_works_as_before(render, tmp_path):
    out, d, log, prune = _probe_repo(render, tmp_path, "def test_x():\n    assert True\n")
    r = prune()
    assert r.returncode == 0, r.stdout + r.stderr
    assert not d.exists() and "pruned specs/013-probe/" in r.stdout


@pytest.mark.parametrize("dirty", ["untracked", "modified"])
def test_prune_refuses_uncommitted_content_and_deletes_nothing(render, tmp_path, dirty):
    out, d, log, prune = _probe_repo(render, tmp_path, "def test_x():\n    assert True\n")
    target = d / ("probes/notes.txt" if dirty == "untracked" else "probes/egress_probe.py")
    target.write_text("work in progress\n")
    r = prune()
    assert r.returncode == 1
    assert "uncommitted or untracked" in r.stderr and "nothing pruned" in r.stderr
    assert target.read_text() == "work in progress\n" and (d / "spec.md").is_file()
    assert not log.exists()


@pytest.mark.parametrize("body, refused", [
    # #206: the plan's archive copy outlives the prune — pointing at it is no reference
    ("ARCHIVED = '.process-work/plans/archive/013-probe.md'\n", False),
    ("ARCHIVED = '.process-work/plans/archive/013-probe.md'  # was specs/013-probe/\n", True),
])
def test_a_reference_to_the_archived_plan_is_no_reference_to_the_spec_dir(render, tmp_path, body, refused):
    out, d, log, prune = _probe_repo(render, tmp_path, "def test_x():\n    assert True\n")
    (out / "tools").mkdir(exist_ok=True)
    (out / "tools/state.py").write_text(body)
    subprocess.run(["git", "add", "-A"], cwd=out, check=True)
    subprocess.run(["git", "commit", "-qm", "referrer"], cwd=out, check=True)
    r = prune()
    assert (r.returncode == 1) is refused, r.stdout + r.stderr


def test_the_spec_template_writes_criteria_the_ac_trace_reads(render, tmp_path):
    """#231 (Kenni #2606): `AK-01` criteria fell out of the trace without a hint."""
    import importlib.util
    out = _render(render, tmp_path)
    spec = importlib.util.spec_from_file_location("ae_231", out / "scripts/process/attest_evidence.py")
    import sys
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        ae = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = ae  # its dataclasses read their module from sys.modules
        spec.loader.exec_module(ae)
    finally:
        sys.path.remove(str(out / "scripts/process"))
    text = (out / OVR / "spec-template.md").read_text()
    ears = [ln for ln in text.splitlines() if ln.lstrip().startswith("- AC-")]
    assert ears and all(ae.AC_LINE.match(ln) for ln in ears), ears
    assert [ae.ac_key(m) for m in ae.AC_ID.finditer("\n".join(ears))] == ["1", "2"]
    assert not ae.AC_ID.search("- AK-01: When x, the system shall y.")
    assert "`AC-<n>`" in text and "`AK-`" in text


# --- #363: the Spec Kit skills must reach every clone ---------------------

SKILLS = ("analyze", "checklist", "clarify", "constitution", "converge",
          "implement", "plan", "specify", "tasks", "taskstoissues")
DROPPED = ("constitution", "implement", "taskstoissues")
SPECKIT_DOC = "docs/process/modules/speckit.md"


def _git(out, *args, check=True):
    return subprocess.run(["git", *args], cwd=out, check=check,
                          capture_output=True, text=True)


def _integration(out, name="claude", files=None, installed=None):
    """What `specify init --integration <name>` leaves: integration.json, the
    harness manifest, and the skill files it lists (dropped ones removed)."""
    files = files if files is not None else [
        f".claude/skills/speckit-{s}/SKILL.md" for s in SKILLS]
    integ = out / ".specify/integrations"
    integ.mkdir(parents=True, exist_ok=True)
    (integ / "speckit.manifest.json").write_text(json.dumps(
        {"integration": "speckit", "version": "0.16.0",
         "files": {".specify/scripts/bash/common.sh": "0"}}))
    (integ / f"{name}.manifest.json").write_text(json.dumps(
        {"integration": name, "version": "0.16.0",
         "files": {f: "0" for f in files}}))
    (out / ".specify/integration.json").write_text(json.dumps(
        {"version": "0.16.0", "installed_integrations": installed or [name],
         "integration": name}))
    for f in files:
        if not any(f"speckit-{d}/" in f or f"speckit.{d}." in f for d in DROPPED):
            (out / f).parent.mkdir(parents=True, exist_ok=True)
            (out / f).write_text("---\nname: x\n---\n")
    return files


def _repo(out, ignore=""):
    if ignore:
        (out / ".gitignore").write_text(ignore)
    for args in (("init", "-q", "-b", "main"), ("config", "user.email", "t@t"),
                 ("config", "user.name", "t"), ("add", "-A"),
                 ("commit", "-q", "-m", "base")):
        _git(out, *args)


def _skill_notes(r):
    return [line for line in r.stdout.splitlines()
            if "speckit: note:" in line and "skill" in line.lower()]


def test_a_fresh_clone_without_committed_skills_is_told_they_were_never_committed(render, tmp_path):
    # Kenni: the skills directory is ignored, so a clone has the manifest but
    # no skill — "restore from git" would be wrong, they were never committed
    out = _render(render, tmp_path)
    _integration(out)
    _repo(out, ".claude/skills/\n")
    import shutil
    shutil.rmtree(out / ".claude/skills")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    notes = _skill_notes(r)
    assert len(notes) == 1, r.stdout
    assert "never committed" in notes[0] and "7 " in notes[0]
    assert ".gitignore:1" in notes[0] and "restore" not in notes[0]


def test_skills_on_disk_but_ignored_are_named_with_the_rule(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    _repo(out, ".claude/skills/\n")
    r = _gate(out)
    notes = _skill_notes(r)
    assert any("never committed" in n and "commit them" in n
               and ".gitignore:1" in n for n in notes), r.stdout
    assert r.returncode == 0


def test_a_tracked_skill_deleted_from_the_checkout_is_restored_from_git(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    _repo(out)
    (out / ".claude/skills/speckit-plan/SKILL.md").unlink()
    r = _gate(out)
    notes = _skill_notes(r)
    assert any("git checkout" in n and "speckit-plan" in n for n in notes), r.stdout
    assert not any("never committed" in n for n in notes)


def test_a_dropped_skill_left_in_the_checkout_is_named(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    p = out / ".claude/skills/speckit-implement/SKILL.md"
    p.parent.mkdir(parents=True)
    p.write_text("x")
    _repo(out)
    r = _gate(out)
    assert any("deliberately removed" in n and "speckit-implement" in n
               for n in _skill_notes(r)), r.stdout


def test_a_tracked_skill_no_manifest_lists_is_an_orphan(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    p = out / ".claude/skills/speckit-oldname/SKILL.md"
    p.parent.mkdir(parents=True)
    p.write_text("x")
    _repo(out)
    r = _gate(out)
    assert any("no manifest lists" in n and "speckit-oldname" in n
               for n in _skill_notes(r)), r.stdout


def test_no_harness_manifest_leaves_the_skills_unverified(render, tmp_path):
    out = _render(render, tmp_path)
    r = _gate(out)
    assert r.returncode == 0
    notes = _skill_notes(r)
    assert len(notes) == 1 and "unverified" in notes[0], r.stdout
    assert "has not run" not in notes[0]


def test_an_unreadable_manifest_is_named(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    (out / ".specify/integrations/claude.manifest.json").write_text("{nope")
    _repo(out)
    r = _gate(out)
    assert r.returncode == 0
    assert any("claude.manifest.json" in n and "unreadable" in n
               for n in _skill_notes(r)), r.stdout


def test_outside_git_the_commit_state_is_unverified(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    r = _gate(out)
    assert r.returncode == 0
    assert any("unverified" in n and "committed" in n for n in _skill_notes(r)), r.stdout


def test_command_file_integrations_are_checked_the_same_way(render, tmp_path):
    out = _render(render, tmp_path)
    files = [f".agents/commands/speckit.{s}.md" for s in SKILLS]
    _integration(out, name="amp", files=files)
    _repo(out, ".agents/commands/\n")
    r = _gate(out)
    assert any("7 /speckit-* skill file(s) never committed" in n
               and ".agents/commands/speckit.analyze.md" in n
               and ".gitignore:1" in n for n in _skill_notes(r)), r.stdout


@pytest.mark.parametrize("parent_ignored", [False, True])
def test_the_documented_gitignore_form_makes_the_skills_committable(render, tmp_path, parent_ignored):
    out = _render(render, tmp_path)
    doc = (out / SPECKIT_DOC).read_text()
    block = doc.split("<!-- gitignore-skills -->")[1].split("```")[1]
    lines = [ln.strip() for ln in block.splitlines()[1:]  # [0] is the fence tag
             if ln.strip() and not ln.strip().startswith("#")]
    assert lines == [".claude/*", "!.claude/skills/", ".claude/skills/*",
                     "!.claude/skills/speckit*"], lines
    if not parent_ignored:  # "the last two lines suffice"
        lines = lines[2:]
    old = ".claude/\n" if parent_ignored else ".claude/skills/\n"
    _integration(out)
    _repo(out, old)
    assert "speckit-plan" not in _git(out, "status", "--porcelain", "-uall").stdout
    (out / ".gitignore").write_text("\n".join(lines) + "\n")
    st = _git(out, "status", "--porcelain", "-uall").stdout
    assert ".claude/skills/speckit-plan/SKILL.md" in st, (lines, st)


def test_committed_skills_give_no_skill_note(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    _repo(out)
    r = _gate(out)
    assert r.returncode == 0 and _skill_notes(r) == [], r.stdout


def test_a_sparse_checkout_without_the_skills_is_no_finding(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    _repo(out)
    for f in (out / ".claude/skills").glob("speckit-*/SKILL.md"):
        rel = f.relative_to(out).as_posix()
        _git(out, "update-index", "--skip-worktree", rel)
        f.unlink()
    r = _gate(out)
    assert _skill_notes(r) == [], r.stdout


def test_an_inactive_integration_manifest_is_not_read(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out, name="copilot", files=[
        f".github/skills/speckit-{s}/SKILL.md" for s in SKILLS])
    _integration(out)  # claude installed last, the only active one
    import shutil
    shutil.rmtree(out / ".github/skills")
    _repo(out)
    r = _gate(out)
    assert _skill_notes(r) == [], r.stdout


def test_the_skill_notes_read_the_same_on_every_run(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    _repo(out, ".claude/skills/\n")
    assert _gate(out).stdout == _gate(out).stdout


def test_an_extension_skill_is_no_orphan(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    p = out / ".claude/skills/speckit-git-commit/SKILL.md"
    p.parent.mkdir(parents=True)
    p.write_text("x")
    (out / ".specify/extensions").mkdir(parents=True)
    (out / ".specify/extensions/.registry").write_text(json.dumps(
        {"schema_version": "1.0", "extensions": {"git": {"version": "1"}}}))
    _repo(out)
    r = _gate(out)
    assert _skill_notes(r) == [], r.stdout


@pytest.mark.parametrize("state", [{}, {"installed_integrations": []}])
def test_an_integration_state_without_a_list_reads_every_manifest(render, tmp_path, state):
    out = _render(render, tmp_path)
    _integration(out)
    (out / ".specify/integration.json").write_text(json.dumps(state))
    _repo(out, ".claude/skills/\n")
    r = _gate(out)
    notes = _skill_notes(r)
    assert any("names no installed integration" in n for n in notes), r.stdout
    assert any("never committed" in n for n in notes), r.stdout


def test_a_staged_skill_is_not_yet_committed(render, tmp_path):
    # a clone gets HEAD, not the index — staged skills still need the commit
    out = _render(render, tmp_path)
    _integration(out)
    _repo(out, ".claude/skills/\n")
    (out / ".gitignore").write_text(".claude/skills/*\n!.claude/skills/speckit*\n")
    _git(out, "add", "-A")
    r = _gate(out)
    notes = _skill_notes(r)
    assert any("never committed" in n and "staged" in n for n in notes), r.stdout
    _git(out, "commit", "-q", "-m", "skills")
    assert _skill_notes(_gate(out)) == []


def test_manifests_without_integration_state_are_all_read_and_named(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    (out / ".specify/integration.json").unlink()
    _repo(out)
    notes = _skill_notes(_gate(out))
    assert len(notes) == 1 and "integration.json" in notes[0], notes


def test_a_file_name_that_is_not_utf8_does_not_crash_the_gate(render, tmp_path):
    import os
    out = _render(render, tmp_path)
    _integration(out)
    d = os.fsencode(out / ".claude/skills")
    with open(os.path.join(d, b"speckit-\xff"), "wb") as fh:
        fh.write(b"x")
    _repo(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "Traceback" not in r.stderr


def test_the_legacy_integration_state_names_the_active_integration(render, tmp_path):
    # Spec Kit itself reads {"integration": "claude"} as installed = [claude]
    out = _render(render, tmp_path)
    _integration(out, name="copilot", files=[".github/skills/speckit-plan/SKILL.md"])
    import shutil
    shutil.rmtree(out / ".github/skills")
    _integration(out)
    (out / ".specify/integration.json").write_text(json.dumps(
        {"version": "0.9.0", "integration": "claude"}))
    _repo(out)
    assert _skill_notes(_gate(out)) == []


@pytest.mark.parametrize("key", [r".claude/skills/speckit-plan/SKILL\u0000.md",
                                 r".claude/sk\ud800ills/speckit-plan/SKILL.md",
                                 r".claude/skills/speckit-plan\udcff/SKILL.md"])  # JSON escapes
def test_odd_manifest_data_never_crashes_the_gate(render, tmp_path, key):
    out = _render(render, tmp_path)
    _integration(out)
    (out / ".specify/integrations/claude.manifest.json").write_text(
        '{"integration": "claude", "files": {"' + key + '": "0"}}')
    _repo(out)
    r = _gate(out)
    assert r.returncode == 0 and "Traceback" not in r.stderr, r.stdout + r.stderr
    if "udcff" in key:  # a lone surrogate reaches the note: printed escaped
        assert "speckit-plan\\udcff" in r.stdout, r.stdout
    else:
        assert any("unverified" in n for n in _skill_notes(r)), r.stdout


def test_a_fifo_where_a_manifest_is_read_does_not_hang_the_gate(render, tmp_path):
    import os
    out = _render(render, tmp_path)
    _integration(out)
    (out / ".specify/integration.json").unlink()
    os.mkfifo(out / ".specify/integration.json")
    r = subprocess.run([sys.executable, str(out / "scripts/process/check_speckit.py"), "."],
                       cwd=out, capture_output=True, text=True, timeout=30)
    assert r.returncode == 0, r.stdout + r.stderr


def test_an_extension_id_exempts_only_its_own_skills(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out)
    p = out / ".claude/skills/speckit-github-sync/SKILL.md"
    p.parent.mkdir(parents=True)
    p.write_text("x")
    (out / ".specify/extensions").mkdir(parents=True)
    (out / ".specify/extensions/.registry").write_text(json.dumps(
        {"extensions": {"git": {}, "": {}}}))
    _repo(out)
    assert any("no manifest lists" in n and "speckit-github-sync" in n
               for n in _skill_notes(_gate(out)))


def test_a_manifest_without_any_skill_is_unverified(render, tmp_path):
    out = _render(render, tmp_path)
    _integration(out, files=[])
    _repo(out)
    notes = _skill_notes(_gate(out))
    assert len(notes) == 1 and "lists no /speckit-* skill" in notes[0], notes


def test_a_stale_legacy_integration_beside_a_default_is_not_read(render, tmp_path):
    # Spec Kit takes `integration` only when `default_integration` is absent
    out = _render(render, tmp_path)
    _integration(out, name="copilot", files=[".github/skills/speckit-plan/SKILL.md"])
    import shutil
    shutil.rmtree(out / ".github/skills")
    _integration(out)
    (out / ".specify/integration.json").write_text(json.dumps(
        {"installed_integrations": ["claude"], "default_integration": "claude",
         "integration": "copilot"}))
    _repo(out)
    assert _skill_notes(_gate(out)) == []


def test_a_symlinked_skills_directory_is_read_through_its_target(render, tmp_path):
    # one committed copy under .agents/skills, .claude/skills links to it
    import os
    import shutil
    out = _render(render, tmp_path)
    _integration(out)
    (out / ".agents").mkdir()
    shutil.move(str(out / ".claude/skills"), str(out / ".agents/skills"))
    os.symlink("../.agents/skills", out / ".claude/skills")
    _repo(out)
    assert _skill_notes(_gate(out)) == []


# --- v2.102 (#443): phases and the brief are headings a reader sees ------------------------

def _tasks(out, text):
    d = out / "specs/001-widget"
    d.mkdir(parents=True, exist_ok=True)
    (d / "tasks.md").write_text(text, encoding="utf-8")
    return d


def test_an_indented_story_phase_is_a_phase(render, tmp_path):
    """v2.102 named change: up to three spaces in is still a heading — the phase owes its test."""
    out = _render(render, tmp_path)
    _tasks(out, "# Tasks\n\n   ## Phase 3: User Story 1 — widget (P1)\n\n- [ ] T001 [US1] Implement widget\n")
    r = _gate(out)
    assert r.returncode == 1 and "User Story 1" in r.stdout and "no task that references a test" in r.stdout


def test_a_commented_story_phase_is_no_phase(render, tmp_path):
    out = _render(render, tmp_path)
    _tasks(out, "# Tasks\n\n## Phase 3: User Story 1 — widget (P1)\n\n- [x] T001 [US1] test in tests/t.py\n\n"
                "<!--\n## Phase 4: User Story 2 — later (P2)\n-->\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_a_commented_owner_brief_is_no_brief(render, tmp_path):
    out = _render(render, tmp_path)
    d = _tasks(out, "# Tasks\n")
    (d / "spec.md").write_text("# Spec\n\n<!--\n## Owner brief\n\nFive sentences.\n-->\n", encoding="utf-8")
    assert "spec.md: no 'Owner brief' section" in _gate(out).stdout
    (d / "spec.md").write_text("# Spec\n\n  ## Owner brief\n\nFive sentences.\n", encoding="utf-8")
    assert "no 'Owner brief'" not in _gate(out).stdout


@pytest.mark.parametrize("name", ["tasks.md", "spec.md"])
def test_a_spec_document_that_reads_two_ways_is_hard(render, tmp_path, name):
    """#443 AC-3..AC-5: its phases or brief could be ones the render does not show."""
    out = _render(render, tmp_path)
    d = _tasks(out, "# Tasks\n")
    for tail, needle in (("```md\n```suffix\n## Phase 3: User Story 1\n```\n", "reads as text, but as quoted"),
                         ("<!--\n```\n-->\n\n## Phase 3: User Story 1\n", "a code fence stands inside"),
                         ("## Owner brief Five\n", "U+2028")):
        (d / name).write_text("# Doc\n\n## Owner brief\n\nok\n\n" + tail, encoding="utf-8")
        r = _gate(out)
        assert r.returncode == 1 and f"{name}: line" in r.stdout and needle in r.stdout, r.stdout
