"""feature-inventory gate (lean pass): capability -> acceptance -> proving
tests; the work-log axis (status, blocked_by, parent) moved to GitHub."""
import json
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

REG = "docs/process/feature-registry"


def _render(render, tmp_path, **extra):
    return render(tmp_path, {"project_name": "d", "modules": {"feature_registry": True}, **extra})


def _gate(out, *args):
    return subprocess.run(
        [sys.executable, str(out / "scripts/process/check_feature_registry.py"), ".", *args],
        cwd=out, capture_output=True, text=True)


def _entry(out, name="STORY-0002.json", **over):
    d = out / REG
    d.mkdir(parents=True, exist_ok=True)
    data = {
        "id": "STORY-0002",
        "title": "Widget capability",
        "story": "As a user, when saving, the system shall persist the widget.",
        "acceptance": [{"id": "AC1", "text": "Saved widgets survive a restart."}],
        "tests": ["tests/test_widget.py"],
    }
    data.update(over)
    (d / name).write_text(json.dumps(data), encoding="utf-8")
    (out / "tests").mkdir(exist_ok=True)
    (out / "tests/test_widget.py").write_text("def test_widget(): pass\n")


def test_empty_inventory_is_note_not_failure(render, tmp_path):
    out = _render(render, tmp_path)
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "no inventory entries yet" in r.stdout


def test_valid_entry_passes(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr


def test_missing_tests_is_hard(render, tmp_path):
    # an inventory entry without a proving test is a claim, not an inventory
    out = _render(render, tmp_path)
    _entry(out, tests=[])
    r = _gate(out)
    assert r.returncode == 1
    assert "non-empty list" in r.stdout


def test_dead_test_path_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, tests=["tests/test_missing.py"])
    r = _gate(out)
    assert r.returncode == 1
    assert "does not exist" in r.stdout


def test_retired_worklog_fields_are_hard(render, tmp_path):
    # status/blocked_by/parent moved to GitHub — a leftover is double bookkeeping
    out = _render(render, tmp_path)
    _entry(out, status="done", blocked_by=["STORY-0001"])
    r = _gate(out)
    assert r.returncode == 1
    assert "retired work-log field" in r.stdout
    assert "GitHub" in r.stdout


def test_duplicate_id_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, name="STORY-0002.json")
    _entry(out, name="STORY-0002-copy.json")
    r = _gate(out)
    assert r.returncode == 1
    assert "duplicate id" in r.stdout


def test_dangling_adr_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, adr="ADR-9999")
    r = _gate(out)
    assert r.returncode == 1
    assert "no file under" in r.stdout


def test_empty_acceptance_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, acceptance=[])
    r = _gate(out)
    assert r.returncode == 1


def test_pytest_node_selector_is_stripped(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, tests=["tests/test_widget.py::test_widget"])
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_example_seed_is_ignored(render, tmp_path):
    out = _render(render, tmp_path)
    assert (out / REG / "STORY-0001.example.json").is_file()
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_unknown_field_is_note_only(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, owner="somebody")
    r = _gate(out)
    assert r.returncode == 0
    assert "unknown field" in r.stdout


def test_invalid_json_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    d = out / REG
    d.mkdir(parents=True, exist_ok=True)
    (d / "STORY-0003.json").write_text("{ nope", encoding="utf-8")
    r = _gate(out)
    assert r.returncode == 1
    assert "invalid JSON" in r.stdout


def test_module_doc_states_inventory_split(render, tmp_path):
    out = _render(render, tmp_path)
    doc = (out / "docs/process/modules/feature-registry.md").read_text()
    # v2.92 D1: the registry holds proven behaviour and addressable targets; the
    # work log stays in GitHub
    assert "Proven behaviour and addressable targets — not a work log" in doc
    assert "GitHub" in doc and '"state": "target"' in doc
    # #404 AC-10: the writing rule and the split rule
    assert "## Writing rule and split rule" in doc
    assert "One behaviour per item, in the present tense" in doc and "Split rule" in doc
    for section in ("## Configuration", "## Overlay: the project's choices", "## Migration"):
        assert section in doc, section
    assert "docs/process/feature-registry.local.json" in doc and "--assign-ids --write" in doc
    # story_order was retired with the work-log axis
    assert not (out / "scripts/process/story_order.py").exists()


# --- v2.92 K0: one owner of configuration and loader (registry_config) ---

LOCAL = "docs/process/feature-registry.local.json"


def _local(out, data):
    (out / LOCAL).write_text(json.dumps(data), encoding="utf-8")


def test_registry_config_is_core(render, tmp_path):
    # Wächter: rendered without the module too — two core gates import it
    out = render(tmp_path, {"project_name": "d"})
    assert (out / "scripts/process/registry_config.py").is_file()
    assert (out / "docs/process/feature-registry.json").is_file()
    assert not (out / "scripts/process/check_feature_registry.py").exists()


def test_local_retired_fields_replace_the_default_list(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"retired_fields": ["blocked_by"]})
    _entry(out, parent="STORY-0001")  # retired by default, not by the project's list
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    _entry(out, blocked_by=["STORY-0001"])
    r = _gate(out)
    assert r.returncode == 1 and "retired work-log field(s) ['blocked_by']" in r.stdout, r.stdout


def test_unknown_config_key_is_hard(render, tmp_path):
    # a typo must not drop a rule silently
    out = _render(render, tmp_path)
    _entry(out)
    _local(out, {"node_chek": "hard"})
    r = _gate(out)
    assert r.returncode == 1 and "unknown key `node_chek`" in r.stdout, r.stdout


def test_unknown_nested_config_key_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    _local(out, {"issues": {"requird": True}})
    r = _gate(out)
    assert r.returncode == 1 and "unknown key `issues.requird`" in r.stdout, r.stdout


def test_comment_keys_are_allowed_at_any_level(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    _local(out, {"_comment": "why we deviate", "issues": {"_comment": "x", "required": False}})
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_invalid_local_config_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    (out / LOCAL).write_text("{ nope", encoding="utf-8")
    r = _gate(out)
    assert r.returncode == 1 and "feature-registry.local.json: invalid JSON" in r.stdout, r.stdout


def test_wrongly_shaped_config_value_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    _local(out, {"layout": "nested"})
    r = _gate(out)
    assert r.returncode == 1 and "`layout` must be one of" in r.stdout, r.stdout
    _local(out, {"issues": None})
    r = _gate(out)
    assert r.returncode == 1 and "`issues` must be an object" in r.stdout, r.stdout
    assert "Traceback" not in r.stderr


# --- v2.92 K1/K2: the keys and the capabilities layout (Kenni's registry) ---

FIX = Path(__file__).parent / "fixtures/kenni-registry"  # two capabilities of Kenni's registry
KREG = "docs/feature-registry"
KENNI = {
    "layout": "capabilities", "root": KREG, "id_pattern": "^{prefix}-US-\\d{3}$",
    "require_registry": True, "story_text_fields": ["title", "as_a", "i_want", "so_that"],
    "story_surfaces": "required", "surfaces": ["web", "ios", "macos", "signal", "cli"],
    "shared_proof_layers": ["backend"], "story_tests": "test_mapping",
    "issues": {"field": "issues", "required": True, "required_for": "covered"},
    "story_status": {"values": ["covered", "partial", "gap", "planned", "deferred"],
                     "deferred": "deferred", "deferred_allows_empty_tests": True},
    "retired_fields": ["blocked_by", "parent", "backlog"], "extra_fields": ["notes"],
    "test_ref_roots": ["backend/", "frontend-react/", "ios/"], "planned_refs": True,
    "node_check": "hard",
}


def _stub_test(out, ref):
    """The file a test ref names, defining each `::` segment (planned refs name none)."""
    if ref.startswith("planned:"):
        return
    base, _, node = ref.partition("::")
    f = out / base
    f.parent.mkdir(parents=True, exist_ok=True)
    have = f.read_text(encoding="utf-8") if f.exists() else ""
    segs = node.split("::") if node else []
    add = "".join(f"def {s}():\n    pass\n" if base.endswith(".py") else f"// {s}\n" for s in segs)
    f.write_text(have + add, encoding="utf-8")


def _kenni(render, tmp_path, *, ids=True, **cfg):
    """Kenni's layout and keys over a copy of two of its capabilities, every test ref
    stubbed; `ids` gives the string items the ids `--assign-ids` would."""
    out = _render(render, tmp_path)
    shutil.copytree(FIX, out / KREG)
    _local(out, {**KENNI, **cfg})
    for p in sorted((out / KREG).glob("*/*.json")):
        if p.name == "_capability.json":
            continue
        d = json.loads(p.read_text(encoding="utf-8"))
        if ids:
            d["acceptance"] = [{"id": f"AC{i}", "text": t} for i, t in enumerate(d["acceptance"], 1)]
        p.write_text(json.dumps(d, indent=2, ensure_ascii=False) + "\n", encoding="utf-8")
        for refs in d["test_mapping"].values():
            for ref in refs:
                _stub_test(out, ref)
    return out


def _edit(out, rel, **over):
    p = out / KREG / rel
    d = json.loads(p.read_text(encoding="utf-8"))
    for key, value in over.items():
        if value is None:
            d.pop(key, None)
        else:
            d[key] = value
    p.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")


def _green_kenni(render, tmp_path, **cfg):
    out = _kenni(render, tmp_path, **cfg)
    _edit(out, "captures/CAP-US-004.json", test_mapping={"web": []})  # deferred, empty list
    return out


def test_kenni_layout_is_green(render, tmp_path):
    # head field inventory_sections, notes, deferred with an empty list, issue lists
    out = _green_kenni(render, tmp_path)
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_kenni_planned_placeholder_and_nodes_are_green(render, tmp_path):
    # K4 on Kenni's own refs: stack roots, `::node` per segment (hard), planned:#n:<text>
    out = _kenni(render, tmp_path)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    ref = "backend/tests/api/v1/test_clients.py::test_gone"
    _edit(out, "clients/CLI-US-002.json", test_mapping={"backend": [ref]})
    r = _gate(out)
    assert r.returncode == 1 and "node 'test_gone' not defined" in r.stdout, r.stdout


def test_without_project_file_the_template_keys_hold(render, tmp_path):
    # Wächter K1: the defaults are today's template behaviour — a story-less
    # Kenni tree under docs/feature-registry is not even read
    out = _render(render, tmp_path)
    shutil.copytree(FIX, out / KREG)
    _entry(out)
    assert _gate(out).returncode == 0


def test_flat_inventory_with_item_test_lists_and_no_surfaces_stays_green(render, tmp_path):
    # Wächter K1/I2: no surfaces declared — an item's plain `tests` list is its one implicit surface
    out = _render(render, tmp_path)
    _entry(out, acceptance=[{"id": "AC1", "text": "Saved.", "tests": ["tests/test_widget.py"]}])
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_required_story_surfaces_empty_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-001.json", surfaces=[])
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-001.json: 'surfaces' must be a non-empty list" in r.stdout, r.stdout


def test_required_story_surfaces_unknown_value_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-001.json", surfaces=["web", "android"])
    r = _gate(out)
    assert r.returncode == 1 and "unknown surface(s) ['android']" in r.stdout, r.stdout


def test_missing_story_text_field_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-001.json", so_that=None)
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-001.json: missing 'so_that'" in r.stdout, r.stdout


def test_unknown_status_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-002.json", status="done")
    r = _gate(out)
    assert r.returncode == 1 and "invalid status 'done'" in r.stdout, r.stdout


def test_missing_status_with_story_status_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-002.json", status=None)
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-002.json: missing 'status'" in r.stdout, r.stdout
    assert "retired" not in r.stdout  # with story_status, status is no retired field


def test_issues_not_a_list_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-002.json", issues="#116")
    r = _gate(out)
    assert r.returncode == 1 and "'issues' must be a list" in r.stdout, r.stdout


def test_issues_missing_when_required_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-002.json", issues=None)
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-002.json: missing 'issues'" in r.stdout, r.stdout


def test_malformed_issue_ref_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-002.json", issues=["116"])
    r = _gate(out)
    assert r.returncode == 1 and "malformed issue ref '116'" in r.stdout, r.stdout


def test_default_issue_field_pr_link_is_a_note_not_a_failure(render, tmp_path):
    """Wächter: Das Template-Feld `issue` ist ein Herkunftsverweis — Issue oder PR (Modul-Doku);
    ein PR-Link oder anderes Format ist ein Hinweis, kein Fehler wie vor v2.92."""
    out = _render(render, tmp_path)
    _entry(out, issue="https://github.com/o/r/pull/12")
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "malformed issue ref" in r.stdout and "note" in r.stdout, r.stdout


def test_default_issue_null_or_non_string_is_no_failure(render, tmp_path):
    """Wächter (v2.92 Refute): `issue: null` gilt als nicht gesetzt, ein anderer Typ ist ein Hinweis."""
    out = _render(render, tmp_path)
    _entry(out, issue=None)
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr
    _entry(out, issue=412)
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "'issue' should be a string" in r.stdout, r.stdout


def test_empty_test_mapping_list_outside_deferred_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-002.json", test_mapping={"ios": []})
    r = _gate(out)
    assert r.returncode == 1 and "'test_mapping.ios' must be a non-empty list" in r.stdout, r.stdout


def test_empty_test_mapping_object_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "captures/CAP-US-004.json", test_mapping={})
    r = _gate(out)
    assert r.returncode == 1 and "'test_mapping' must be a non-empty object" in r.stdout, r.stdout


def test_require_registry_with_missing_root_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, KENNI)
    r = _gate(out)
    assert r.returncode == 1 and "docs/feature-registry does not exist" in r.stdout, r.stdout


def test_json_in_the_root_of_the_capabilities_layout_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    (out / KREG / "documents.json").write_text("{}", encoding="utf-8")
    r = _gate(out)
    assert r.returncode == 1 and "documents.json: JSON directly in docs/feature-registry" in r.stdout, r.stdout


def test_example_json_in_the_root_stays_allowed(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    (out / KREG / "STORY-0001.example.json").write_text("{}", encoding="utf-8")
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_filename_must_match_the_id(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    (out / KREG / "clients/CLI-US-002.json").rename(out / KREG / "clients/CLI-US-009.json")
    r = _gate(out)
    assert r.returncode == 1 and "filename must match story id 'CLI-US-002'" in r.stdout, r.stdout


def test_directory_must_match_the_capability(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/_capability.json", capability="customers")
    r = _gate(out)
    assert r.returncode == 1 and "directory name must match capability 'customers'" in r.stdout, r.stdout


def test_head_without_prefix_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/_capability.json", prefix=None)
    r = _gate(out)
    assert r.returncode == 1 and "clients/_capability.json: 'prefix'" in r.stdout, r.stdout


def test_id_with_a_foreign_prefix_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/_capability.json", prefix="CAP")
    r = _gate(out)
    assert r.returncode == 1 and "'id' must match ^CAP-US-\\d{3}$, got 'CLI-US-001'" in r.stdout, r.stdout


def test_schema_version_2_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/_capability.json", schema_version=2)
    r = _gate(out)
    assert r.returncode == 1 and "schema_version must be 1" in r.stdout, r.stdout


def test_empty_capability_under_require_registry_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    (out / KREG / "empty").mkdir()
    (out / KREG / "empty/_capability.json").write_text(json.dumps(
        {"schema_version": 1, "capability": "empty", "prefix": "EMP"}), encoding="utf-8")
    r = _gate(out)
    assert r.returncode == 1 and "docs/feature-registry/empty: a capability without stories" in r.stdout, r.stdout


def test_unknown_test_mapping_key_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-002.json", test_mapping={"android": ["backend/tests/api/v1/test_clients.py"]})
    r = _gate(out)
    assert r.returncode == 1 and "unknown test_mapping key(s) ['android']" in r.stdout, r.stdout


def test_covered_without_issue_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/CLI-US-001.json", issues=[])
    r = _gate(out)
    assert r.returncode == 1 and "status 'covered' needs at least one ref in 'issues'" in r.stdout, r.stdout


# --- v2.92 K4: test refs ---

def test_dead_node_is_a_note_by_default(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, tests=["tests/test_widget.py::test_gone"])
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "node 'test_gone' not defined in tests/test_widget.py" in r.stdout, r.stdout


def test_dead_node_is_hard_with_node_check_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"node_check": "hard"})
    _entry(out, tests=["tests/test_widget.py::test_gone"])
    r = _gate(out)
    assert r.returncode == 1 and "node 'test_gone' not defined" in r.stdout, r.stdout
    _entry(out, tests=["tests/test_widget.py::test_widget"])
    assert _gate(out).returncode == 0


def test_every_node_segment_is_checked(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"node_check": "hard"})
    _entry(out, tests=["tests/test_widget.py::TestBox::test_widget::test_lid"])
    (out / "tests/test_widget.py").write_text("class TestBox:\n    def test_widget(self): pass\n")
    r = _gate(out)
    assert r.returncode == 1 and "node 'test_lid'" in r.stdout and "'TestBox'" not in r.stdout, r.stdout


def test_node_in_a_non_python_file_is_a_substring(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"node_check": "hard"})
    (out / "web").mkdir()
    (out / "web/box.spec.ts").write_text("test('opens the box', () => {});\n")
    _entry(out, tests=["web/box.spec.ts::opens the box"])
    assert _gate(out).returncode == 0
    _entry(out, tests=["web/box.spec.ts::closes the box"])
    r = _gate(out)
    assert r.returncode == 1 and "node 'closes the box' not found in web/box.spec.ts" in r.stdout, r.stdout


def test_unparsable_python_follows_node_check(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, tests=["tests/test_widget.py::test_widget"])
    (out / "tests/test_widget.py").write_text("def test_widget(:\n")
    r = _gate(out)
    assert r.returncode == 0 and "cannot parse tests/test_widget.py" in r.stdout, r.stdout
    _local(out, {"node_check": "hard"})
    r = _gate(out)
    assert r.returncode == 1 and "cannot parse tests/test_widget.py" in r.stdout, r.stdout


def test_ref_outside_the_test_ref_roots_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"test_ref_roots": ["backend/"]})
    _entry(out)
    r = _gate(out)
    assert r.returncode == 1 and "must start with one of ['backend/']" in r.stdout, r.stdout


def test_planned_ref_only_with_planned_refs(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, tests=["tests/test_widget.py", "planned:#12:x"])
    r = _gate(out)
    assert r.returncode == 1 and "planned:#12:x" in r.stdout and "planned_refs" in r.stdout, r.stdout
    _local(out, {"planned_refs": True})
    assert _gate(out).returncode == 0
    _entry(out, tests=["tests/test_widget.py", "planned:12:x"])
    r = _gate(out)
    assert r.returncode == 1 and "malformed placeholder" in r.stdout, r.stdout


def test_a_planned_ref_is_never_proof(render, tmp_path):
    # an entry whose only test is a placeholder proves nothing
    out = _render(render, tmp_path)
    _local(out, {"planned_refs": True})
    _entry(out, tests=["planned:#12:the widget test"])
    r = _gate(out)
    assert r.returncode == 1 and "no existing test" in r.stdout, r.stdout


# --- v2.92 I1: item ids (#404 AC-1, AC-14) ---

def test_item_without_id_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, acceptance=[{"text": "Saved widgets survive a restart."}])
    r = _gate(out)
    assert r.returncode == 1 and "acceptance[0] has no 'id'" in r.stdout and "--assign-ids" in r.stdout, r.stdout


def test_string_item_is_hard(render, tmp_path):
    # Kenni's items today: plain strings, references by position
    out = _kenni(render, tmp_path, ids=False)
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-001.json: acceptance[0] has no 'id'" in r.stdout, r.stdout


def test_duplicate_item_id_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, acceptance=[{"id": "AC1", "text": "a"}, {"id": "AC1", "text": "b"}])
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC1 is used twice" in r.stdout, r.stdout


def test_lower_case_item_id_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, acceptance=[{"id": "ac1", "text": "a"}])
    r = _gate(out)
    assert r.returncode == 1 and "acceptance[0] 'id' must match ^AC[1-9]\\d*$, got 'ac1'" in r.stdout, r.stdout


# --- v2.92 I2: item fields (#404 AC-2, AC-3, AC-3a, AC-15, AC-22) ---

def _item(out, rel, **fields):
    """CLI-US-001's (web, ios, macos) first item, with `fields` set on it."""
    p = out / KREG / rel
    d = json.loads(p.read_text(encoding="utf-8"))
    d["acceptance"][0].update(fields)
    p.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")


BACKEND_TEST = "backend/tests/api/v1/test_clients.py"
WEB_TEST = "frontend-react/src/api/engagements.test.ts"


def test_item_fields_on_kenni_are_green(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", surfaces=["web", "ios"], state={"web": "proven", "ios": "target"},
          issue="#874", tests={"web": [WEB_TEST]}, design="anchor reserved for #404 B")
    _item(out, "clients/CLI-US-002.json", owned_by="backend", tests={"backend": [BACKEND_TEST]})
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_report_states_the_owned_by_share_per_capability(render, tmp_path):
    # #404 AC-22: client items drifting into "owned_by" show up in the number
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-002.json", owned_by="backend", tests={"backend": [BACKEND_TEST]})
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "items owned_by a shared proof layer, per capability: captures 0/40, clients 1/21" in r.stdout, r.stdout


def test_item_surfaces_outside_the_story_are_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-002.json", surfaces=["web"])  # the story is ios, macos
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-002#AC1: surfaces ['web'] outside" in r.stdout, r.stdout


def test_state_key_outside_the_item_surfaces_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", surfaces=["web"], state={"ios": "proven"})
    r = _gate(out)
    assert r.returncode == 1 and "state key(s) ['ios'] outside the item's surfaces" in r.stdout, r.stdout


def test_unknown_state_value_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", state="done")
    r = _gate(out)
    assert r.returncode == 1 and "state must be 'proven' or 'target'" in r.stdout, r.stdout


def test_target_without_issue_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", state={"web": "target"})
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-001#AC1: state 'target' needs an 'issue'" in r.stdout, r.stdout


# --- #441: issues and implementations per surface, capability groups ---

@pytest.mark.parametrize(("issue", "finding"), [
    ({"ios": "#123", "android": "example/app#456"}, ""),
    ("#123", ""),
    ({"ios": "#123"}, "surface 'android' with state 'target' needs an 'issue' map entry"),
    ({"ios": "#123", "android": "#456", "macos": "#789"}, "issue key 'macos' is outside"),
    ({"ios": "#123", "android": "#456", "web": "#789"}, "issue key 'web' needs state 'target'"),
    ({"ios": "#123", "android": [456]}, "issue.android: malformed issue ref"),
])
def test_item_issue_map(render, tmp_path, issue, finding):
    out = _render(render, tmp_path)
    _local(out, {"surfaces": ["web", "ios", "android"]})
    _entry(out, acceptance=[{"id": "AC1", "text": "Preferences persist.",
                             "state": {"ios": "target", "android": "target"}, "issue": issue}])
    r = _gate(out)
    assert r.returncode == bool(finding) and finding in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize(("state", "issue", "finding"), [
    ("target", {"ios": "#123"}, ""),
    ("proven", {}, ""),
    ("target", {}, "surface 'ios' with state 'target' needs an 'issue' map entry"),
    ("proven", {"ios": "#123"}, "issue key 'ios' needs state 'target'"),
])
def test_issue_map_on_a_single_named_surface(render, tmp_path, state, issue, finding):
    out = _render(render, tmp_path)
    _local(out, {"surfaces": ["web", "ios"]})
    _entry(out, acceptance=[{"id": "AC1", "text": "Preferences persist.", "surfaces": ["ios"],
                             "state": state, "issue": issue}])
    r = _gate(out)
    assert r.returncode == bool(finding) and finding in r.stdout, r.stdout + r.stderr


def test_issue_map_needs_named_surfaces(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, acceptance=[{"id": "AC1", "text": "Preferences persist.", "state": "target", "issue": {}}])
    r = _gate(out)
    assert r.returncode == 1 and "an implicit surface takes a single issue ref" in r.stdout, r.stdout


WEB_IMPL = "src/preferences.ts::savePreferences"
IOS_IMPL = "src/Preferences.swift::save"


@pytest.mark.parametrize(("impl", "finding"), [
    ({"web": WEB_IMPL, "ios": IOS_IMPL}, ""),
    ({"web": WEB_IMPL}, "surface 'ios' with state 'target' needs an 'impl' ref"),
    ({"ios": IOS_IMPL}, "surface 'web' with state 'proven' needs an 'impl' ref"),
    ({"web": WEB_IMPL, "ios": "src/gone.swift::save"}, "implementation file does not exist"),
    ({"web": "src/preferences.ts::onlyCalled", "ios": IOS_IMPL}, "symbol 'onlyCalled' not declared"),
    ({"web": "src/preferences.ts::onlyCommented", "ios": IOS_IMPL}, "symbol 'onlyCommented' not declared"),
    ({"web": "tests/test_widget.py::test_widget", "ios": IOS_IMPL}, "implementation ref names a test file"),
    ({"web": "src/PreferencesTests.swift::save", "ios": IOS_IMPL}, "implementation ref names a test file"),
    ({"web": "src/preferences.ts", "ios": IOS_IMPL}, "must be 'path::symbol'"),
    ({"web": WEB_IMPL, "ios": "src/Preferences.swift::PreferencesStore::save"}, "with one symbol"),
    ({"web": "../preferences.ts::savePreferences", "ios": IOS_IMPL}, "must be inside the repository"),
    ({"web": WEB_IMPL, "ios": IOS_IMPL, "backend": WEB_IMPL}, "impl key 'backend' is neither"),
])
def test_item_implementation_refs(render, tmp_path, impl, finding):
    out = _render(render, tmp_path)
    _local(out, {"surfaces": ["web", "ios", "android"], "shared_proof_layers": ["backend"],
                 "implementation_refs": {"built_but_unproven_issues": ["example/app#123"]}})
    (out / "src").mkdir()
    (out / "src/preferences.ts").write_text(
        "export const savePreferences = () => onlyCalled();\n/* function onlyCommented() {} */\n",
        encoding="utf-8",
    )
    swift_source = "final class PreferencesStore {\n  public func save() {}\n}\n"
    for name in ("Preferences.swift", "PreferencesTests.swift"):
        (out / "src" / name).write_text(swift_source, encoding="utf-8")
    _entry(out, acceptance=[{"id": "AC1", "text": "Preferences persist.",
                             "state": {"ios": "target", "android": "target"},
                             "issue": {"ios": "https://github.com/Example/App/issues/123", "android": "#456"},
                             "impl": impl}])
    r = _gate(out)
    assert r.returncode == bool(finding) and finding in r.stdout, r.stdout + r.stderr


def test_target_without_implementation_can_be_unbuilt(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"surfaces": ["web"], "implementation_refs": {"built_but_unproven_issues": ["#123"]}})
    _entry(out, acceptance=[{"id": "AC1", "text": "Preferences persist.", "state": "target", "issue": "#456"}])
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr


@pytest.mark.parametrize(("filename", "code", "symbol", "finding"), [
    ("preferences.js", "class Preferences { save() {} }", "save", ""),
    ("preferences.ts", "class Preferences { private async save(): Promise<void> {} }", "save", ""),
    ("preferences.ts", "class Preferences { private async save() { onlyCalled(); } }", "onlyCalled",
     "symbol 'onlyCalled' not declared"),
    ("preferences.ts", "class Preferences { save() { if (ready) {} } }", "if",
     "symbol 'if' not declared"),
    ("preferences.ts", "export declare function save(): void;", "save", "symbol 'save' not declared"),
    ("preferences.d.ts", "declare function save(): void;", "save", "must name a Python, Swift"),
    ("preferences.d.mts", "declare function save(): void;", "save", "must name a Python, Swift"),
    ("preferences.pyi", "def save(): ...", "save", "must name a Python, Swift"),
    ("preferences.swiftinterface", "public func save()", "save", "must name a Python, Swift"),
    ("preferences.json", '{"example": "function save() {}"}', "save", "must name a Python, Swift"),
    ("preferences.md", "```ts\nfunction save() {}\n```", "save", "must name a Python, Swift"),
    ("preferences.txt", "function save() {}", "save", "must name a Python, Swift"),
    ("preferences.stories.tsx", "export function save() {}", "save", "names a test file"),
])
def test_implementation_symbol_source_forms(render, tmp_path, filename, code, symbol, finding):
    out = _render(render, tmp_path)
    _local(out, {"surfaces": ["web"], "implementation_refs": {}})
    (out / filename).write_text(code, encoding="utf-8")
    _entry(out, acceptance=[{"id": "AC1", "text": "Preferences persist.",
                             "impl": {"web": f"{filename}::{symbol}"}}])
    r = _gate(out)
    assert r.returncode == bool(finding) and finding in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize(("refs", "finding"), [
    (["service.py::ReminderService.reopen", "api.py::reopen_reminder"], ""),
    (["service.py::ReminderService.reopen", "api.py::missing"], "symbol 'missing' not declared"),
    (["service.py::ReminderService.close", "api.py::reopen_reminder"], "symbol 'ReminderService.close' not declared"),
    (["service.py::ReminderService::reopen"], "with one symbol"),
    ([], "must contain at least one implementation ref"),
])
def test_implementation_refs_resolve_python_class_members_in_a_list(render, tmp_path, refs, finding):
    out = _render(render, tmp_path)
    _local(out, {"surfaces": ["web"], "implementation_refs": {}})
    (out / "service.py").write_text(
        "class ReminderService:\n    async def reopen(self): pass\n"
        "class OtherService:\n    async def close(self): pass\n",
        encoding="utf-8",
    )
    (out / "api.py").write_text("def reopen_reminder(): pass\n", encoding="utf-8")
    _entry(out, acceptance=[{"id": "AC1", "text": "A reminder can be reopened.", "impl": {"web": refs}}])
    r = _gate(out)
    assert r.returncode == bool(finding) and finding in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize(("target", "finding"), [
    ("outside.py", "implementation path must be inside the repository"),
    ("repo/tests/test_widget.py", "implementation ref names a test file"),
])
def test_implementation_ref_checks_the_resolved_path(render, tmp_path, target, finding):
    out = _render(render, tmp_path / "repo")
    _local(out, {"surfaces": ["web"], "implementation_refs": {}})
    _entry(out, acceptance=[{"id": "AC1", "text": "Preferences persist.",
                             "impl": {"web": "preferences.py::test_widget"}}])
    (tmp_path / "outside.py").write_text("def test_widget(): pass\n", encoding="utf-8")
    try:
        (out / "preferences.py").symlink_to(tmp_path / target)
    except OSError as exc:
        pytest.skip(f"symlinks unavailable: {exc}")
    r = _gate(out)
    assert r.returncode == 1 and finding in r.stdout, r.stdout + r.stderr


@pytest.mark.parametrize(("local", "finding"), [
    ({"implementation_refs": {"built_but_unproven_issues": ["unknown"]}, "surfaces": ["web"]},
     "malformed issue ref 'unknown'"),
    ({"implementation_refs": {}}, "`implementation_refs` needs declared `surfaces`"),
    ({"capability_groups": True}, "`capability_groups` needs the capabilities layout"),
])
def test_registry_extension_config_is_validated(render, tmp_path, local, finding):
    out = _render(render, tmp_path)
    _local(out, local)
    r = _gate(out)
    assert r.returncode == 1 and finding in r.stdout, r.stdout + r.stderr


def test_owned_layer_can_implement_shared_behaviour(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"surfaces": ["web", "ios"], "shared_proof_layers": ["backend"], "implementation_refs": {}})
    (out / "preferences.py").write_text("def save_preferences(): pass\n", encoding="utf-8")
    _entry(out, acceptance=[{"id": "AC1", "text": "Preferences persist.", "owned_by": "backend",
                             "impl": {"backend": "preferences.py::save_preferences"}}])
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr


def test_bare_built_issue_matches_configured_repo(render, tmp_path):
    out = _render(render, tmp_path, modules={"feature_registry": True, "github_issues": True},
                  github_repo="example/app")
    _local(out, {"surfaces": ["web"], "implementation_refs": {"built_but_unproven_issues": ["#123"]}})
    _entry(out, acceptance=[{"id": "AC1", "text": "Preferences persist.", "state": "target",
                             "issue": "example/app#123"}])
    r = _gate(out)
    assert r.returncode == 1 and "surface 'web' with state 'target' needs an 'impl' ref" in r.stdout, r.stdout


@pytest.mark.parametrize(("group", "finding"), [
    ("preferences", ""),
    ("sharing", "group 'sharing' is not declared"),
    ([], "'group' must be a non-empty string"),
])
def test_story_group_is_local_to_capability(render, tmp_path, group, finding):
    out = _render(render, tmp_path)
    _local(out, {"layout": "capabilities", "capability_groups": True})
    for name, groups in [("settings", ["preferences", "notifications"]), ("files", ["sharing"])]:
        folder = out / REG / name
        folder.mkdir()
        (folder / "_capability.json").write_text(
            json.dumps({"schema_version": 1, "capability": name, "groups": groups}), encoding="utf-8",
        )
    _entry(out, name="settings/STORY-0002.json", group=group)
    r = _gate(out)
    assert r.returncode == bool(finding) and finding in r.stdout, r.stdout + r.stderr


def test_impl_and_groups_are_opt_in(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, group="preferences", acceptance=[{"id": "AC1", "text": "Preferences persist.",
                                                  "impl": {"web": "broken"}}])
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "unknown item field(s) ['impl']" in r.stdout and "unknown field(s) ['group']" in r.stdout


def test_tests_list_on_two_surfaces_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", surfaces=["web", "ios"], tests=[WEB_TEST])
    r = _gate(out)
    assert r.returncode == 1 and "a plain 'tests' list fits an item with exactly one surface" in r.stdout, r.stdout


def test_tests_list_on_one_surface_is_green(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", surfaces=["web"], tests=[WEB_TEST])
    assert _gate(out).returncode == 0


def test_tests_key_for_a_surface_the_item_lacks_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", surfaces=["web"], tests={"ios": [WEB_TEST]})
    r = _gate(out)
    assert r.returncode == 1 and "tests key 'ios' is neither one of the item's surfaces" in r.stdout, r.stdout


def test_shared_layer_tests_without_owned_by_are_hard(render, tmp_path):
    # a backend test must not stand in for client behaviour (AC-22)
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", tests={"backend": [BACKEND_TEST]})
    r = _gate(out)
    assert r.returncode == 1 and "tests key 'backend' is a shared proof layer" in r.stdout, r.stdout


def test_owned_by_outside_the_shared_layers_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", owned_by="server")
    r = _gate(out)
    assert r.returncode == 1 and "owned_by 'server' is not one of shared_proof_layers" in r.stdout, r.stdout


def test_dead_item_test_path_is_hard(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _item(out, "clients/CLI-US-001.json", tests={"web": ["frontend-react/gone.test.ts"]})
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-001#AC1: tests.web: test path does not exist" in r.stdout, r.stdout


def test_item_surfaces_without_project_surfaces_are_a_note(render, tmp_path):
    # AC-3: no declared surfaces — a note asking to declare them, no subset check
    out = _render(render, tmp_path)
    _entry(out, acceptance=[{"id": "AC1", "text": "a", "surfaces": ["web"], "state": "proven",
                             "tests": ["tests/test_widget.py"]}])
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "STORY-0002#AC1: item 'surfaces' without project surfaces — declare `surfaces`" in r.stdout, r.stdout


def test_implicit_surface_rejects_a_state_map(render, tmp_path):
    # AC-3a: one implicit surface takes a single state value, not a map
    out = _render(render, tmp_path)
    _entry(out, acceptance=[{"id": "AC1", "text": "a", "state": {"web": "proven"}}])
    r = _gate(out)
    assert r.returncode == 1 and "state key(s) ['web'] outside the item's surfaces" in r.stdout, r.stdout


def test_story_without_surfaces_falls_back_to_the_project_surfaces(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"surfaces": ["web", "ios"], "story_surfaces": "optional"})
    _entry(out, acceptance=[{"id": "AC1", "text": "a", "surfaces": ["ios"], "tests": ["tests/test_widget.py"]}])
    assert _gate(out).returncode == 0
    _entry(out, acceptance=[{"id": "AC1", "text": "a", "surfaces": ["cli"]}])
    r = _gate(out)
    assert r.returncode == 1 and "surfaces ['cli'] outside" in r.stdout, r.stdout


def test_strict_item_tests_off_is_one_note_per_capability(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    notes = [line for line in r.stdout.splitlines() if "acceptance item(s) without an existing test" in line]
    assert len(notes) == 2 and any("docs/feature-registry/clients: 21 " in n for n in notes), notes


def test_strict_item_tests_on_fails_an_item_without_tests(render, tmp_path):
    out = _green_kenni(render, tmp_path, strict_item_tests=True)
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-001#AC1: no existing test (strict_item_tests)" in r.stdout, r.stdout


# --- v2.92 M1: --assign-ids [--write] ---

def _raw_entry(out, text, name="STORY-0002.json"):
    d = out / REG
    d.mkdir(parents=True, exist_ok=True)
    (d / name).write_text(text, encoding="utf-8")
    return d / name


def _acceptance(path):
    return json.loads(path.read_text(encoding="utf-8"))["acceptance"]


def test_assign_ids_numbers_strings_by_position(render, tmp_path):
    out = _render(render, tmp_path)
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": ["a", "b", {"text": "c"}]}, indent=2))
    r = _gate(out, "--assign-ids", "--write")
    assert r.returncode == 0, r.stdout
    assert _acceptance(p) == [{"id": "AC1", "text": "a"}, {"id": "AC2", "text": "b"},
                              {"id": "AC3", "text": "c"}]


def test_assign_ids_collision_takes_the_maximum_plus_one(render, tmp_path):
    # v2.93 I4.5: a story holding an id numbers every new item from its maximum, not by position
    out = _render(render, tmp_path)
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": [
        "a", "b", {"id": "AC2", "text": "c"}, "d"]}, indent=2))
    r = _gate(out, "--assign-ids", "--write")
    assert r.returncode == 0, r.stdout
    assert [i["id"] for i in _acceptance(p)] == ["AC3", "AC4", "AC2", "AC5"]
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": [
        {"id": "AC2", "text": "a"}, "b", "c"]}, indent=2))
    assert _gate(out, "--assign-ids", "--write").returncode == 0
    assert [i["id"] for i in _acceptance(p)] == ["AC2", "AC3", "AC4"]


def test_assign_ids_reports_a_nonconforming_id(render, tmp_path):
    out = _render(render, tmp_path)
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": [{"id": "AC-1", "text": "a"}, "b"]}))
    r = _gate(out, "--assign-ids", "--write")
    assert r.returncode == 1 and "STORY-0002: item id 'AC-1' does not match" in r.stdout, r.stdout
    assert [i["id"] for i in _acceptance(p)] == ["AC-1", "AC2"]  # reported, never rewritten


def test_assign_ids_without_write_changes_nothing(render, tmp_path):
    out = _render(render, tmp_path)
    text = json.dumps({"id": "STORY-0002", "acceptance": ["a"]}, indent=2) + "\n"
    p = _raw_entry(out, text)
    r = _gate(out, "--assign-ids")
    assert r.returncode == 0 and "would assign 1 item id(s)" in r.stdout and "--write" in r.stdout, r.stdout
    assert p.read_text(encoding="utf-8") == text


def test_assign_ids_twice_changes_nothing_the_second_time(render, tmp_path):
    out = _render(render, tmp_path)
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": ["a", "b"]}, indent=4))
    assert _gate(out, "--assign-ids", "--write").returncode == 0
    once = p.read_text(encoding="utf-8")
    r = _gate(out, "--assign-ids", "--write")
    assert r.returncode == 0 and "nothing to assign" in r.stdout, r.stdout
    assert p.read_text(encoding="utf-8") == once


def test_assign_ids_keeps_indent_and_umlauts(render, tmp_path):
    out = _render(render, tmp_path)
    p = _raw_entry(out, '{\n    "id": "STORY-0002",\n    "acceptance": [\n        "Größe ändert sich"\n    ]\n}')
    assert _gate(out, "--assign-ids", "--write").returncode == 0
    assert p.read_text(encoding="utf-8") == (
        '{\n    "id": "STORY-0002",\n    "acceptance": [\n        {\n'
        '            "id": "AC1",\n            "text": "Größe ändert sich"\n        }\n    ]\n}\n')


def test_assign_ids_migrates_the_kenni_layout(render, tmp_path):
    out = _kenni(render, tmp_path, ids=False)
    _edit(out, "captures/CAP-US-004.json", test_mapping={"web": []})
    assert _gate(out).returncode == 1  # string items carry no id yet
    r = _gate(out, "--assign-ids", "--write")
    assert r.returncode == 0 and "docs/feature-registry/clients/CLI-US-002.json: assigned 13 item id(s)" \
        in r.stdout, r.stdout
    items = _acceptance(out / KREG / "clients/CLI-US-002.json")
    assert [i["id"] for i in items] == [f"AC{n}" for n in range(1, 14)]
    assert _gate(out).returncode == 0
    head = (out / KREG / "clients/_capability.json").read_text(encoding="utf-8")
    assert '"prefix": "CLI"' in head  # heads are no stories: untouched


def test_an_empty_root_is_refused(render, tmp_path):
    """v2.92 Code-Review: ein leerer `root` hieße die Repo-Wurzel."""
    out = _render(render, tmp_path)
    (out / "docs/process/feature-registry.local.json").write_text(json.dumps({"root": " "}))
    r = _gate(out)
    assert r.returncode == 1 and "`root` must be a path inside the repository" in r.stdout, r.stdout


# --- v2.93 I4: stable item ids (#404 AC-18, AC-19, AC-20) ---

def _items(*ids, text="Behaviour {n}."):
    return [{"id": f"AC{n}", "text": text.format(n=n)} for n in ids]


def _story(out, *ids, name="STORY-0002.json", **over):
    """STORY-0002 with the items `ids` (texts `Behaviour <n>.`), and `over` on top."""
    _entry(out, name=name, **{"acceptance": _items(*ids), **over})


def _git(out, *args):
    return subprocess.run(["git", "-c", "commit.gpgsign=false", "-c", "user.name=t",
                           "-c", "user.email=t@t", *args],
                          cwd=out, check=True, capture_output=True, text=True).stdout


def _fork(out):
    """The tree so far is main's; `feature` forks from it with a commit of its own."""
    _git(out, "init", "-q", "-b", "main")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "base")
    _git(out, "checkout", "-qb", "feature")
    _git(out, "commit", "-q", "--allow-empty", "-m", "branch")


# I4.1: the form of `retired`, read without a base

def test_retired_form_is_green(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 3, 4, retired=[{"id": "AC2", "split_into": ["AC3", "AC4"]}, {"id": "AC5"}])
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_retired_id_that_is_still_an_item_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, retired=[{"id": "AC2"}])
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC2 is retired and still an acceptance item" in r.stdout, r.stdout


def test_retired_twice_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, retired=[{"id": "AC2"}, {"id": "AC2"}])
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC2 is retired twice" in r.stdout, r.stdout


def test_split_into_a_foreign_or_retired_id_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, retired=[{"id": "AC2", "split_into": ["AC7"]}])
    r = _gate(out)
    assert r.returncode == 1 and "split_into names 'AC7', no item of this story" in r.stdout, r.stdout
    _story(out, 1, retired=[{"id": "AC2", "split_into": ["AC3"]}, {"id": "AC3"}])
    r = _gate(out)
    assert r.returncode == 1 and "split_into names 'AC3', itself retired" in r.stdout, r.stdout


def test_retired_malformed_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    for retired, want in ((["AC2"], "retired[0] must be an object with an 'id'"),
                          ({"id": "AC2"}, "'retired' must be a list"),
                          ([{"id": "ac2"}], "retired[0] 'id' must match"),
                          ([{"id": "AC2", "split_into": []}], "'split_into' must be a non-empty list")):
        _story(out, 1, retired=retired)
        r = _gate(out)
        assert r.returncode == 1 and want in r.stdout, (retired, r.stdout)


# I4.2/I4.3: compared with the fork point

def test_an_item_gone_without_retired_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    _fork(out)
    _story(out, 1, 2)
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC3 is gone without an entry in 'retired'" in r.stdout, r.stdout
    _story(out, 1, 2, retired=[{"id": "AC3"}])
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_a_removed_retired_entry_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, retired=[{"id": "AC3"}])
    _fork(out)
    _story(out, 1, 2)
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC3 is retired at the base, its 'retired' entry is gone" \
        in r.stdout, r.stdout


def test_a_new_id_below_the_base_maximum_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, 4, 5)
    _fork(out)
    _story(out, 1, 2, 3, 4, 5)
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC3 is new but not higher than AC5" in r.stdout \
        and "AC6 or higher" in r.stdout, r.stdout


def test_a_new_id_equal_to_a_retired_one_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, retired=[{"id": "AC3"}])
    _fork(out)
    _story(out, 1, 2, 3, retired=[{"id": "AC3"}])
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC3 is retired and still an acceptance item" in r.stdout, r.stdout
    _story(out, 1, 2, 3)
    r = _gate(out)
    assert r.returncode == 1 and "its 'retired' entry is gone" in r.stdout, r.stdout


def test_ids_compare_by_number(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, *range(1, 10))
    _fork(out)
    _story(out, *range(1, 11))  # AC10 > AC9, though "AC10" < "AC9" as text
    assert _gate(out).returncode == 0
    _git(out, "checkout", "-q", "main")
    _story(out, 1, 2, 10)
    _git(out, "commit", "-qam", "base AC10")
    _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "main")
    _story(out, 1, 2, 9, 10)
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC9 is new but not higher than AC10" in r.stdout, r.stdout


def _renumbered():
    """AC3 dropped, AC4…AC10 moved down to AC3…AC9, AC10 retired."""
    moved = [{"id": f"AC{n}", "text": f"Behaviour {n + 1}."} for n in range(3, 10)]
    return {"acceptance": _items(1, 2) + moved, "retired": [{"id": "AC10"}]}


def test_renumbered_items_are_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, *range(1, 11))
    _fork(out)
    _entry(out, **_renumbered())
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC4's text now stands under STORY-0002#AC3 — renumbered?" \
        in r.stdout, r.stdout
    assert "retire AC4 with `split_into` naming AC3" in r.stdout, r.stdout


def test_whitespace_does_not_hide_a_renumbering(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2)
    _fork(out)
    _entry(out, acceptance=[{"id": "AC2", "text": "Behaviour  1. "}, {"id": "AC3", "text": "x"}],
           retired=[{"id": "AC1"}])
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC1's text now stands under STORY-0002#AC2" in r.stdout, r.stdout


def test_renumbering_guards_against_false_alarms(render, tmp_path):
    """Wächter: two base items with one text, a copied item, a split target keeping the old
    wording and an item moving to another story are no renumbering."""
    out = _render(render, tmp_path)
    _entry(out, acceptance=_items(1, 2, text="Same.") + _items(3, 4))
    _entry(out, name="STORY-0003.json", id="STORY-0003", acceptance=_items(1))
    _fork(out)
    _entry(out, acceptance=_items(1, text="Same.") + _items(3, 4) + _items(6, 8, text="Behaviour 4.")
           + _items(7), retired=[{"id": "AC2", "split_into": ["AC6"]}])
    r = _gate(out)
    assert r.returncode == 0, r.stdout  # AC2 retired (shared text), AC4 copied to AC6, AC8
    _entry(out, acceptance=_items(1, 3), retired=[{"id": "AC2"}, {"id": "AC4", "split_into": ["AC5"]}]
           + [], **{})
    r = _gate(out)
    assert r.returncode == 1 and "no item of this story" in r.stdout, r.stdout  # AC5 must stand
    _entry(out, acceptance=_items(1, 3) + [{"id": "AC5", "text": "Behaviour 4."}],
           retired=[{"id": "AC2"}, {"id": "AC4", "split_into": ["AC5"]}])
    assert _gate(out).returncode == 0  # a split target with the old wording
    _entry(out, acceptance=_items(1, 3), retired=[{"id": "AC2"}, {"id": "AC4"}])
    _entry(out, name="STORY-0003.json", id="STORY-0003", acceptance=_items(1, 2, text="Behaviour 4."))
    r = _gate(out)
    assert r.returncode == 0, r.stdout  # AC4's text moved to another story


def test_a_moved_story_is_found_by_its_id(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2)
    _fork(out)
    (out / REG / "STORY-0002.json").unlink()
    _story(out, 1, 2, name="widget.json")
    assert _gate(out).returncode == 0
    _story(out, 1, name="widget.json")
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC2 is gone" in r.stdout, r.stdout


def test_a_story_with_a_new_id_is_found_by_its_path(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2)
    _fork(out)
    _story(out, 1, 2, id="STORY-0009")
    assert _gate(out).returncode == 0
    _story(out, 1, id="STORY-0009")
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0009#AC2 is gone" in r.stdout, r.stdout


def test_a_new_and_a_deleted_story_are_green(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2)
    _story(out, 1, name="STORY-0003.json", id="STORY-0003")
    _fork(out)
    (out / REG / "STORY-0003.json").unlink()
    _story(out, 4, name="STORY-0004.json", id="STORY-0004")
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_the_capabilities_layout_is_compared_too(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _fork(out)
    p = out / KREG / "clients/CLI-US-002.json"
    d = json.loads(p.read_text(encoding="utf-8"))
    d["acceptance"] = d["acceptance"][:-1]
    p.write_text(json.dumps(d, indent=2, ensure_ascii=False), encoding="utf-8")
    r = _gate(out)
    assert r.returncode == 1 and "CLI-US-002#AC13 is gone without an entry in 'retired'" in r.stdout, r.stdout


# I4.2 without a base: a note each, never an error or a silent pass

def _gone_without_base(out):
    """AC3 removed without `retired` — red with a base; the gate must say why it is not."""
    _story(out, 1, 2)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "retired" not in r.stdout, r.stdout  # test :360's rule holds for these notes too
    return r.stdout


def test_no_config_at_the_base_is_a_note(render, tmp_path):
    # Kenni's switch-over branch: feature-registry.json is not on its main
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    cfg = (out / "docs/process/feature-registry.json").read_text(encoding="utf-8")
    (out / "docs/process/feature-registry.json").unlink()
    _fork(out)
    (out / "docs/process/feature-registry.json").write_text(cfg, encoding="utf-8")
    assert "no base registry: docs/process/feature-registry.json is not at" in _gone_without_base(out)


@pytest.mark.parametrize("text, want", [("{ nope", "cannot be read"),
                                        ('{"layout": "nested"}', "is unusable (`layout` 'nested'"),
                                        ('{"root": "../x"}', "is unusable (`root` must be a path")])
def test_an_unreadable_or_invalid_base_config_is_a_note(render, tmp_path, text, want):
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    _local(out, {})
    (out / LOCAL).write_text(text, encoding="utf-8")
    _fork(out)
    _local(out, {})
    stdout = _gone_without_base(out)
    assert "no base registry: the configuration at" in stdout and want in stdout, stdout


def test_a_base_blob_that_is_no_utf8_is_a_note(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    (out / REG / "STORY-0005.json").write_bytes(b'{"id": "STORY-0005", "title": "\xff"}')
    _fork(out)
    (out / REG / "STORY-0005.json").unlink()
    stdout = _gone_without_base(out)
    assert "no base registry: docs/process/feature-registry at" in stdout and "no UTF-8" in stdout, stdout


@pytest.mark.parametrize("kind", ["symlink", "submodule"])
def test_a_symlink_or_submodule_in_the_base_registry_is_a_note(render, tmp_path, kind):
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    _git(out, "init", "-q", "-b", "main")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "seed")
    if kind == "symlink":
        (out / REG / "README.md").symlink_to("STORY-0002.json")  # any entry, not only *.json
        _git(out, "add", "-A")
    else:
        head = _git(out, "rev-parse", "HEAD").strip()
        _git(out, "update-index", "--add", "--cacheinfo", f"160000,{head},{REG}/vendored")
    _git(out, "commit", "-qm", "base")
    _git(out, "checkout", "-qb", "feature")
    _git(out, "commit", "-q", "--allow-empty", "-m", "branch")
    stdout = _gone_without_base(out)
    assert "no base registry" in stdout and "is a symlink or submodule" in stdout, stdout


def test_on_the_integration_branch_it_is_a_note(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    _git(out, "init", "-q", "-b", "main")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "base")
    assert "no fork point to compare with (on the integration branch" in _gone_without_base(out)


def test_a_shallow_clone_is_a_note_naming_unshallow(render, tmp_path):
    out = _render(render, tmp_path / "p")
    _story(out, 1, 2, 3)
    _fork(out)
    _git(out, "checkout", "-q", "main")
    (out / "m.txt").write_text("main moves on\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "main moves on")  # the fork is no longer main's tip
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--no-single-branch", "-b", "feature",
                    f"file://{out}", str(shallow)], check=True, capture_output=True)
    stdout = _gone_without_base(shallow)
    assert "no fork point with origin/main in this history" in stdout and "git fetch --unshallow" in stdout, stdout


def _criss_cross(out):
    """main and feature merged each other: two merge bases."""
    _git(out, "init", "-q", "-b", "main")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "base")
    _git(out, "checkout", "-qb", "feature")
    (out / "a1.md").write_text("a1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "a1")
    _git(out, "checkout", "-q", "main")
    (out / "b1.md").write_text("b1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-qm", "b1")
    b1 = _git(out, "rev-parse", "HEAD").strip()
    _git(out, "merge", "-q", "--no-ff", "-m", "main takes feature", "feature")
    _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "--no-ff", "-m", "feature takes main", b1)


def test_a_criss_cross_is_a_note(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    _criss_cross(out)
    assert "no fork point to compare with: it is ambiguous" in _gone_without_base(out)


# #430: git that cannot run is no "no base"

def _gate_env(out, env, *args):
    return subprocess.run(
        [sys.executable, str(out / "scripts/process/check_feature_registry.py"), ".", *args],
        cwd=out, capture_output=True, text=True, env=env)


@pytest.mark.parametrize("case", ["no-git-on-path", "stale-gitfile", "git-dir-missing"])
def test_git_that_cannot_run_reds_the_registry_gate(render, tmp_path, case):
    import os
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    _fork(out)
    _story(out, 1, 2)  # AC3 gone: only a base would see it
    env = dict(os.environ)
    if case == "no-git-on-path":
        (tmp_path / "bin").mkdir()
        env["PATH"] = str(tmp_path / "bin")
    elif case == "stale-gitfile":
        shutil.rmtree(out / ".git")
        (out / ".git").write_text(f"gitdir: {tmp_path}/gone/.git/worktrees/out\n")
    else:
        env["GIT_DIR"] = str(tmp_path / "missing")
    r = _gate_env(out, env)
    assert r.returncode == 1 and "git cannot run" in r.stdout, r.stdout + r.stderr
    w = _gate_env(out, env, "--assign-ids")  # no base read: retired ids could come back
    assert w.returncode == 1 and "assign-ids: FAILED" in w.stdout and "git cannot run" in w.stdout, w.stdout


def test_a_plain_tree_stays_a_note(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2)
    r = _gate(out)
    assert r.returncode == 0 and "no fork point to compare with (on the integration branch" in r.stdout, r.stdout


def test_a_timeout_in_the_base_search_reds_the_registry_gate(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    _fork(out)
    _story(out, 1, 2)
    for words in (["merge-base", "--all"], ["for-each-ref"]):
        code = ("import runpy, subprocess, sys; real = subprocess.run\n"
                "def run(args, *a, **kw):\n"
                f"    if isinstance(args, list) and args[:1] == ['git'] and all(w in args for w in {words!r}):\n"
                "        raise subprocess.TimeoutExpired(args, 60)\n"
                "    return real(args, *a, **kw)\n"
                "subprocess.run = run\n"
                "sys.argv = ['check_feature_registry.py', '.']\n"
                "runpy.run_path('scripts/process/check_feature_registry.py', run_name='__main__')\n")
        r = subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True)
        assert r.returncode == 1 and "git cannot run" in r.stdout, (words, r.stdout + r.stderr)


# I4.4: refs inside the registry

def test_a_ref_to_an_item_is_green_also_in_a_test_ref(render, tmp_path):
    out = _render(render, tmp_path)
    (out / "web").mkdir()
    (out / "web/box.spec.ts").write_text("test('STORY-0003#AC1 saves', () => {});\n")
    _story(out, 1, links=["see STORY-0003#AC1"])
    _entry(out, name="STORY-0003.json", id="STORY-0003",
           acceptance=[{"id": "AC1", "text": "a", "tests": ["web/box.spec.ts::STORY-0003#AC1 saves"]}])
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    _entry(out, name="STORY-0003.json", id="STORY-0003",
           acceptance=[{"id": "AC2", "text": "a", "tests": ["web/box.spec.ts::STORY-0003#AC1 saves"]}],
           retired=[{"id": "AC1"}])
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0003.json: STORY-0003#AC1 is retired — point the ref" in r.stdout, r.stdout


def test_a_ref_to_a_retired_id_is_a_note_with_split_into_else_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 3, 4, retired=[{"id": "AC2", "split_into": ["AC3", "AC4"]}, {"id": "AC1"}],
           links=["STORY-0002#AC2"])
    r = _gate(out)
    assert r.returncode == 0 and "STORY-0002#AC2 is retired, split into AC3, AC4" in r.stdout, r.stdout
    _story(out, 3, 4, retired=[{"id": "AC2", "split_into": ["AC3", "AC4"]}, {"id": "AC1"}],
           links=["STORY-0002#AC1"])
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC1 is retired — point the ref" in r.stdout, r.stdout


def test_a_ref_to_an_unknown_story_or_id_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, links=["STORY-0004#AC1", "STORY-0002#AC7"])
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0004#AC1 names no story of the registry" in r.stdout \
        and "STORY-0002#AC7 names no item of STORY-0002" in r.stdout, r.stdout


def test_a_ref_in_a_capability_head_is_checked(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    _edit(out, "clients/_capability.json", summary="see CLI-US-001#AC99")
    r = _gate(out)
    assert r.returncode == 1 and "clients/_capability.json: CLI-US-001#AC99 names no item" in r.stdout, r.stdout


def test_a_url_anchor_without_a_story_id_is_no_ref(render, tmp_path):
    """Wächter: `#AC4` behind a URL is no registry ref."""
    out = _render(render, tmp_path)
    _story(out, 1, links=["https://example.com/spec#AC4", "x#AC4"])
    r = _gate(out)
    assert r.returncode == 0, r.stdout


# I4.5: --assign-ids never gives an id again

def test_assign_ids_in_a_story_with_ids_takes_the_maximum(render, tmp_path):
    out = _render(render, tmp_path)
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": [
        {"id": "AC1", "text": "a"}, {"id": "AC2", "text": "b"}, {"id": "AC5", "text": "c"}, "d"]}))
    assert _gate(out, "--assign-ids", "--write").returncode == 0
    assert [i["id"] for i in _acceptance(p)] == ["AC1", "AC2", "AC5", "AC6"]  # not AC4
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": _items(*range(1, 9)) + ["new"],
                                    "retired": [{"id": "AC9"}]}))
    assert _gate(out, "--assign-ids", "--write").returncode == 0
    assert _acceptance(p)[-1]["id"] == "AC10"
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": ["new"], "retired": [{"id": "AC3"}]}))
    assert _gate(out, "--assign-ids", "--write").returncode == 0
    assert _acceptance(p) == [{"id": "AC4", "text": "new"}]  # a retired entry alone counts too


def test_assign_ids_reads_the_base(render, tmp_path):
    # AC9 of the base removed without `retired`, a string appended: AC10, not AC9
    out = _render(render, tmp_path)
    _story(out, *range(1, 10))
    _fork(out)
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": _items(*range(1, 9)) + ["new"]}))
    r = _gate(out, "--assign-ids", "--write")
    assert r.returncode == 0, r.stdout
    assert _acceptance(p)[-1] == {"id": "AC10", "text": "new"}


def test_assign_ids_without_a_readable_fork_point_notes_it_and_goes_on(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, *range(1, 10))
    _criss_cross(out)
    p = _raw_entry(out, json.dumps({"id": "STORY-0002", "acceptance": _items(*range(1, 9)) + ["new"]}))
    r = _gate(out, "--assign-ids", "--write")
    assert r.returncode == 0, r.stdout
    assert "assign-ids: note: the fork point cannot be told" in r.stdout, r.stdout
    assert _acceptance(p)[-1] == {"id": "AC9", "text": "new"}  # this tree only


# I4.6: stable_ids

def test_stable_ids_false_at_base_and_branch_switches_the_comparison_off(render, tmp_path):
    """Wächter: both say false — an item gone without `retired` and a dangling ref are green."""
    out = _render(render, tmp_path)
    _local(out, {"stable_ids": False})
    _story(out, 1, 2, 3)
    _fork(out)
    _story(out, 1, 2, links=["STORY-0002#AC3"])
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_stable_ids_false_on_the_branch_only_keeps_it_on(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, 2, 3)
    _fork(out)
    _local(out, {"stable_ids": False})
    _story(out, 1, 2)
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC3 is gone" in r.stdout, r.stdout


def test_stable_ids_no_boolean_at_the_base_counts_as_true(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"stable_ids": "no"})
    _story(out, 1, 2, 3)
    _fork(out)
    _local(out, {"stable_ids": False})
    _story(out, 1, 2)
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC3 is gone" in r.stdout, r.stdout
    assert "`stable_ids` at the base is 'no', no boolean — it counts as true" in r.stdout, r.stdout


def test_stable_ids_no_boolean_on_the_branch_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _local(out, {"stable_ids": "no"})
    _story(out, 1)
    r = _gate(out)
    assert r.returncode == 1 and "`stable_ids` must be true or false" in r.stdout, r.stdout


def test_doc_and_config_state_stable_ids(render, tmp_path):
    out = _render(render, tmp_path)
    doc = (out / "docs/process/modules/feature-registry.md").read_text(encoding="utf-8")
    assert "## Stable ids" in doc and '"split_into"' in doc and "| `stable_ids` | `true` |" in doc
    assert "a changed comma escapes it" in doc and "`git fetch --unshallow`" in doc
    cfg = json.loads((out / "docs/process/feature-registry.json").read_text(encoding="utf-8"))
    assert cfg["stable_ids"] is True and "retired" in cfg["_comment"]["stable_ids"]


# --- v2.99 G1: a retired story stays as its tombstone (#428 AC-1, AC-3, AC-4) ---

def _tombstone(out, *retired, sid="STORY-0003", into=("STORY-0002",), **over):
    """`sid` retired into `into`: no item, the ids it gave in `retired`, no tests; a None
    in `over` drops that key."""
    data = {"id": sid, "title": "Old widget", "story": "As a user, the old widget did it.",
            "acceptance": [], "retired": [{"id": f"AC{n}"} for n in retired],
            "retired_into": list(into), **over}
    (out / REG).mkdir(parents=True, exist_ok=True)
    (out / REG / f"{sid}.json").write_text(json.dumps({k: v for k, v in data.items() if v is not None}),
                                           encoding="utf-8")


def _hard(stdout):
    return [line for line in stdout.splitlines() if line.startswith("  - ")]


def test_a_tombstone_is_green_and_counts_as_no_missing_coverage(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1)
    _tombstone(out, 1, 2, 3)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "STORY-0003" not in r.stdout, r.stdout  # no note on the tombstone either
    assert "1 acceptance item(s) without an existing test" in r.stdout, r.stdout  # STORY-0002's
    _tombstone(out, 1, into=())  # no successor
    assert _gate(out).returncode == 0


def test_a_tombstone_needs_no_status_issue_or_tests_in_the_kenni_layout(render, tmp_path):
    out = _green_kenni(render, tmp_path)
    p = out / KREG / "clients/CLI-US-003.json"
    stone = {"id": "CLI-US-003", "title": "Alt", "as_a": "Seb", "i_want": "x", "so_that": "y",
             "surfaces": ["ios"], "acceptance": [], "retired": [{"id": "AC1"}],
             "retired_into": ["CLI-US-002"]}
    p.write_text(json.dumps(stone), encoding="utf-8")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    p.write_text(json.dumps({**stone, "status": "covered", "test_mapping": {}}), encoding="utf-8")
    r = _gate(out)
    assert r.returncode == 0, r.stdout  # required_for "covered" needs no issue on a tombstone
    p.write_text(json.dumps({**stone, "status": "done"}), encoding="utf-8")
    r = _gate(out)
    assert r.returncode == 1 and "invalid status 'done'" in r.stdout, r.stdout  # a status still counts


def test_empty_acceptance_without_retired_into_names_the_marker(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, acceptance=[], retired=[{"id": "AC1"}])
    r = _gate(out)
    assert r.returncode == 1 and "'acceptance' must be a non-empty list" in r.stdout \
        and "'retired_into'" in r.stdout, r.stdout


@pytest.mark.parametrize("over, want", [
    ({"acceptance": _items(4)}, "STORY-0003#AC4 is an item of a retired story"),
    ({"acceptance": None}, "a retired story keeps 'acceptance': []"),
    ({"retired": []}, "a retired story lists every id it gave in 'retired'"),
    ({"retired": None}, "a retired story lists every id it gave in 'retired'"),
    ({"tests": ["tests/test_widget.py"]}, "a retired story proves nothing"),
    ({"retired": [{"id": "AC1", "split_into": ["AC2"]}]},
     "STORY-0003#AC1: a retired story splits into no item — name the successor in 'retired_into'"),
    ({"retired_into": "STORY-0002"}, "'retired_into' must be a list of story ids"),
    ({"retired_into": [7]}, "'retired_into' must be a list of story ids"),
    ({"retired_into": ["STORY-0009"]}, "retired_into names STORY-0009, no story of the registry"),
    ({"retired_into": ["STORY-0003"]}, "retired_into names STORY-0003 itself"),
])
def test_a_malformed_tombstone_is_hard_with_one_finding(render, tmp_path, over, want):
    out = _render(render, tmp_path)
    _story(out, 1)
    _tombstone(out, 1, **over)
    r = _gate(out)
    assert r.returncode == 1 and want in r.stdout, r.stdout
    assert len(_hard(r.stdout)) == 1, r.stdout


def test_a_chain_of_tombstones_is_green_and_a_cycle_is_hard(render, tmp_path):
    # a later retirement need not rewrite older tombstones (r2 N2) — but the chain must end
    out = _render(render, tmp_path)
    _story(out, 1)
    _tombstone(out, 1, into=("STORY-0004",))
    _tombstone(out, 1, sid="STORY-0004", into=("STORY-0002",))
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    _tombstone(out, 1, sid="STORY-0004", into=("STORY-0003",))
    r = _gate(out)
    assert r.returncode == 1 and "closes a cycle: STORY-0003 -> STORY-0004 -> STORY-0003" in r.stdout, r.stdout
    assert len(_hard(r.stdout)) == 1, r.stdout


def test_a_ref_to_a_tombstone_item_is_a_note_naming_its_successor_else_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1, links=["see STORY-0003#AC2"])
    _tombstone(out, 1, 2)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "STORY-0003#AC2 is retired with its story, which went into STORY-0002" in r.stdout, r.stdout
    _tombstone(out, 1, 2, into=())
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0003#AC2 is retired — point the ref" in r.stdout, r.stdout


def test_a_tombstone_gone_from_the_base_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1)
    _tombstone(out, 1, 2)
    _story(out, 1, name="STORY-0004.json", id="STORY-0004")
    _fork(out)
    (out / REG / "STORY-0004.json").unlink()  # a live story may still be deleted
    assert _gate(out).returncode == 0
    (out / REG / "STORY-0003.json").unlink()
    want = "STORY-0003 is a retired story at the base and gone — a retired story stays as its tombstone"
    r = _gate(out)
    assert r.returncode == 1 and want in r.stdout, r.stdout
    _tombstone(out, 1, 2, sid="STORY-0005")  # paired by id, not by path
    (out / REG / "STORY-0005.json").rename(out / REG / "STORY-0003.json")
    r = _gate(out)
    assert r.returncode == 1 and want in r.stdout, r.stdout


def test_reviving_a_tombstone_follows_the_stable_id_rules(render, tmp_path):
    out = _render(render, tmp_path)
    _story(out, 1)
    _tombstone(out, 1, 2)
    _fork(out)
    live = {"retired_into": None, "tests": ["tests/test_widget.py"]}
    _tombstone(out, 1, 2, acceptance=_items(2), **live)
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0003#AC2 is retired and still an acceptance item" in r.stdout, r.stdout
    _tombstone(out, 2, acceptance=_items(1), **live)
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0003#AC1 is retired at the base, its 'retired' entry is gone" \
        in r.stdout, r.stdout
    _tombstone(out, 1, 2, acceptance=_items(3), **live)
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_doc_and_config_state_how_a_story_retires(render, tmp_path):
    out = _render(render, tmp_path)
    doc = (out / "docs/process/modules/feature-registry.md").read_text(encoding="utf-8")
    assert "## Retiring a story" in doc and '"retired_into"' in doc
    assert "a retired story stays as its tombstone" in doc and "cycle" in doc and "train" in doc
    cfg = json.loads((out / "docs/process/feature-registry.json").read_text(encoding="utf-8"))
    assert "retired_into" in cfg["_comment"]["stable_ids"]


# --- v2.93 B3: an item's `design` anchor `<round>/<view>#<state>` (#404 AC-4) ---

DC = "docs/process/design-contracts"
ROUND1 = "docs/design/concepts/web-round-1"


def _with_rounds(render, tmp_path):
    """Both modules; a `web` entry referencing the round `web-round-1`, whose states.json
    has the view `shell-open` with the state `default`."""
    out = render(tmp_path, {"project_name": "d",
                            "modules": {"feature_registry": True, "design_contracts": True}})
    _round_states(out, ROUND1)
    _contract_entry(out, "web", ROUND1)
    return out


def _round_states(out, folder, view="shell-open", state="default"):
    (out / folder).mkdir(parents=True, exist_ok=True)
    (out / folder / "states.json").write_text(json.dumps(
        {"schema_version": 1, "views": [{"id": view, "states": [{"id": state}]}]}), encoding="utf-8")


def _contract_entry(out, surface, reference):
    (out / DC).mkdir(parents=True, exist_ok=True)
    (out / DC / f"{surface}.json").write_text(json.dumps(
        {"surface": surface, "contract": f"docs/design/{surface}-contract.md", "status": "draft",
         "pin": "opaque", "id_prefixes": ["S"], "reference": reference}), encoding="utf-8")


def _anchored(out, design):
    _entry(out, acceptance=[{"id": "AC1", "text": "Saved widgets survive a restart.", "design": design}])


def test_an_anchor_into_a_referenced_round_is_green(render, tmp_path):
    out = _with_rounds(render, tmp_path)
    _anchored(out, "web-round-1/shell-open#default")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "anchor" not in r.stdout, r.stdout
    _anchored(out, ["web-round-1/shell-open#default"])
    r = _gate(out)
    assert r.returncode == 0, r.stdout


@pytest.mark.parametrize("design, want", [
    ("web-round-1/shell-closed#default", "names view 'shell-closed', which web-round-1 does not list"),
    ("web-round-1/shell-open#offline",
     "names state 'offline', which view 'shell-open' of web-round-1 does not render"),
    ("web-round-9/shell-open#default", "names round 'web-round-9', which no design-contract entry"),
    ("shell-open#default", "is no anchor `<round>/<view>#<state>`"),
    (["web-round-1/shell-open#default", 3], "'design' must be an anchor"),
    (7, "'design' must be an anchor"),
])
def test_an_anchor_that_resolves_to_nothing_is_hard(render, tmp_path, design, want):
    out = _with_rounds(render, tmp_path)
    _anchored(out, design)
    r = _gate(out)
    assert r.returncode == 1 and "STORY-0002#AC1" in r.stdout and want in r.stdout, r.stdout


def test_two_reference_folders_of_one_name_are_hard(render, tmp_path):
    out = _with_rounds(render, tmp_path)
    _round_states(out, "docs/design/ios/web-round-1")
    _contract_entry(out, "ios", "docs/design/ios/web-round-1")
    _anchored(out, "web-round-1/shell-open#default")
    r = _gate(out)
    assert r.returncode == 1 and "round name 'web-round-1' names 2 reference folders" in r.stdout, r.stdout


def test_two_entries_on_one_reference_are_one_round(render, tmp_path):
    """Wächter: the same folder in two entries, written `x` and `x/`, is the shared round."""
    out = _with_rounds(render, tmp_path)
    _contract_entry(out, "ios", f"{ROUND1}/")
    _anchored(out, "web-round-1/shell-open#default")
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_an_anchor_into_an_older_round_is_a_note(render, tmp_path):
    out = _with_rounds(render, tmp_path)
    _round_states(out, "docs/design/concepts/web-round-0")
    _anchored(out, "web-round-0/shell-open#default")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert ("STORY-0002#AC1: anchor 'web-round-0/shell-open#default': round 'web-round-0' is no "
            "entry's reference") in r.stdout, r.stdout
    _anchored(out, "web-round-0/shell-open#loading")
    r = _gate(out)
    assert r.returncode == 1 and "names state 'loading'" in r.stdout, r.stdout


def test_without_the_design_contracts_module_design_stays_unchecked(render, tmp_path):
    """Wächter: without the design-contracts module `design` is not read."""
    out = _render(render, tmp_path)
    _anchored(out, "nowhere/at#all")
    r = _gate(out)
    assert r.returncode == 0 and "anchor" not in r.stdout, r.stdout
    _anchored(out, 7)
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_the_doc_states_the_anchor_form(render, tmp_path):
    out = _render(render, tmp_path)
    doc = (out / "docs/process/modules/feature-registry.md").read_text(encoding="utf-8")
    assert "`<round>/<view>#<state>`" in doc and "Accepted, not yet checked" not in doc


def test_registry_reports_non_utf8_story_cleanly(render, tmp_path):
    out = _render(render, tmp_path)
    reg = out / "docs/process/feature-registry"
    (reg / "STORY-0001.json").write_bytes(b'{"id": "\xff\xfe"}')
    r = _gate(out)
    assert r.returncode == 1
    assert "Traceback" not in r.stderr
    assert "invalid JSON" in r.stdout
