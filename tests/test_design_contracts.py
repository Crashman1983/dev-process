import hashlib
import os
import json
import subprocess
import sys
from pathlib import Path

import pytest

REG = "docs/process/design-contracts"
CONTRACT = "docs/design/web-contract.md"
IOS_CONTRACT = "docs/design/ios-contract.md"
ROUND = "docs/design/concepts/web-round-1"
REVIEW = "docs/design/concepts/web-round-1-independent-review.md"
ADR = "docs/process/adr/adr-0009-web-visual-language.md"

CONTRACT_TEXT = """# Web design contract

**Status:** accepted

## 2. Screens (S*)

| S01 | Overview |

## 3.3 Elevation (E*)

| E1 | docked |

## 4. Components

### C01 Composer
- hit area 44 pt

### C02 Status pill
- AX3 reflows to two lines
"""


def _render(render, tmp_path, **mods):
    m = {"design_contracts": True}
    m.update(mods)
    return render(tmp_path, {"project_name": "d", "modules": m})


def _gate(out: Path):
    return subprocess.run(
        [sys.executable, str(out / "scripts/process/check_design_contracts.py"), str(out)],
        capture_output=True, text=True)


def _seal(out: Path, *args):
    return subprocess.run([sys.executable, str(out / "scripts/process/seal.py"), *args],
                          cwd=out, capture_output=True, text=True)


def _sha(p: Path) -> str:
    return hashlib.sha256(p.read_bytes()).hexdigest()


def _write(out: Path, rel: str, text: str) -> Path:
    p = out / rel
    p.parent.mkdir(parents=True, exist_ok=True)
    p.write_text(text, encoding="utf-8")
    return p


def _entry(out: Path, **over) -> dict:
    c = out / CONTRACT
    if not c.exists():
        _write(out, CONTRACT, CONTRACT_TEXT)
    data = {"surface": "web", "contract": CONTRACT, "status": "draft",
            "pin": f"sha256:{_sha(c)}", "id_prefixes": ["S", "C", "E", "AX"]}
    data.update(over)
    _write(out, f"{REG}/web.json", json.dumps(data))
    return data


def _accepted(out: Path, decision: str = "GO", **over) -> dict:
    _write(out, ADR, "# ADR-0009: web visual language\n\n## Status\nAccepted\n")
    _write(out, REVIEW, f"# Review\n\n**Decision:** {decision}\n")
    return _entry(out, status="accepted", adr=ADR, review=REVIEW, **over)


# --- presence ---------------------------------------------------------------

def test_module_off_absent_on_present(render, tmp_path):
    off = render(tmp_path / "off", {"project_name": "d"})
    assert not (off / "scripts/process/check_design_contracts.py").exists()
    assert not (off / "scripts/process/seal.py").exists()
    on = _render(render, tmp_path / "on")
    assert (on / "scripts/process/check_design_contracts.py").is_file()
    assert (on / "scripts/process/seal.py").is_file()
    assert (on / "docs/process/modules/design-contracts.md").is_file()
    assert (on / f"{REG}/surface.example.json").is_file()
    for t in ("surface-contract.md", "independent-review.md", "round-README.md", "states.example.json"):
        assert (on / f"{REG}/templates/{t}").is_file()


def test_module_is_in_the_standard_set_and_missing_key_means_off(render_raw, tmp_path):
    # default answers: on. An adopter whose recorded modules mapping predates
    # the module (re-asserted as --data on update) renders with it OFF, never
    # with a crash — the documented path is to add the key to the answers.
    std = render_raw(tmp_path / "std", {"project_name": "d"})
    assert (std / "scripts/process/check_design_contracts.py").is_file()
    old = render_raw(tmp_path / "old", {"project_name": "d", "modules": {
        "speckit": False, "doc_drift_gate": False, "arch_onboarding": False,
        "feature_registry": False, "github_issues": False, "contracts": False,
        "git_hooks": False, "security_floor": False, "sbom": False,
        "telemetry": False, "arch_docs": False, "github_master": False}})
    assert not (old / "scripts/process/check_design_contracts.py").exists()
    assert "design-contracts" not in (old / "CLAUDE.md").read_text()


def test_gate_runner_runs_it(render, tmp_path):
    out = _render(render, tmp_path)
    subprocess.run(["git", "init", "-q", "-b", "main"], cwd=out, check=True)
    r = subprocess.run([sys.executable, str(out / "scripts/process/gate_runner.py"), "--all-notes"],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    assert "design-contracts: note: no design contracts yet" in r.stdout


# --- registry + pin -------------------------------------------------------------

def test_empty_registry_is_a_note(render, tmp_path):
    out = _render(render, tmp_path)
    r = _gate(out)
    assert r.returncode == 0 and "no design contracts yet" in r.stdout


def test_valid_draft_passes_with_draft_note(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "is a draft" in r.stdout


def test_pin_drift_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    (out / CONTRACT).write_text(CONTRACT_TEXT + "\n### C03 New thing\n")
    r = _gate(out)
    assert r.returncode == 1 and "changed without a re-pin" in r.stdout
    # opaque pin: drift degrades to a note
    _entry(out, pin="design-system:v3")
    (out / CONTRACT).write_text(CONTRACT_TEXT + "\n### C03 New thing\n")
    r = _gate(out)
    assert r.returncode == 0 and "opaque pin" in r.stdout


def test_structure_errors_are_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _write(out, f"{REG}/web.json", "{not json")
    assert _gate(out).returncode == 1
    _write(out, f"{REG}/web.json", json.dumps({"surface": "ios", "contract": CONTRACT,
                                               "status": "draft", "pin": "x",
                                               "id_prefixes": ["C"]}))
    r = _gate(out)
    assert r.returncode == 1 and "must equal the filename stem" in r.stdout
    _entry(out, status="final")
    assert "'status' must be one of" in _gate(out).stdout
    _entry(out, id_prefixes=[])
    assert "'id_prefixes'" in _gate(out).stdout
    _entry(out, contract="../outside.md")
    assert "escapes the repo root" in _gate(out).stdout
    _entry(out, contract="docs/design/missing.md")
    assert "not committed" in _gate(out).stdout


def test_duplicate_id_heading_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    c = _write(out, CONTRACT, CONTRACT_TEXT + "\n### C01 Composer again\n")
    _entry(out, pin=f"sha256:{_sha(c)}")
    r = _gate(out)
    assert r.returncode == 1 and "ID C01 is defined by 2 headings" in r.stdout


# --- accepted needs ADR + independent GO ---------------------------------------

def test_accepted_requires_adr_and_go(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, status="accepted")
    r = _gate(out)
    assert r.returncode == 1
    assert "requires 'adr'" in r.stdout and "requires 'review'" in r.stdout
    _accepted(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "no sealed reference" in r.stdout
    _accepted(out, decision="NO GO")
    r = _gate(out)
    assert r.returncode == 1 and "did not clear it" in r.stdout
    _write(out, REVIEW, "# Review\n\nlooks fine\n")
    r = _gate(out)
    assert r.returncode == 1 and "records no decision line" in r.stdout
    # German decision line is read too
    _write(out, REVIEW, "# Review\n\nEntscheidung: GO mit Auflage\n")
    assert _gate(out).returncode == 0


# --- plans cite real IDs ------------------------------------------------------------

def test_plan_citing_undefined_id_is_hard(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-09-15-composer.md").write_text("# Plan\n\ntier: 2\ndesign-contract: web\n\nImplements C01 and E1.\n")
    assert _gate(out).returncode == 0
    (plans / "2026-09-15-composer.md").write_text("# Plan\n\ntier: 2\ndesign-contract: web\n\nImplements C07.\n")
    r = _gate(out)
    assert r.returncode == 1 and "cites web design-contract ID C07" in r.stdout
    # archived plans are history: never scanned
    (plans / "2026-09-15-composer.md").unlink()
    (plans / "archive").mkdir(exist_ok=True)
    (plans / "archive/2026-01-01-old.md").write_text("Implements C99.\n")
    assert _gate(out).returncode == 0
    # spec plans count as active plans
    _write(out, "specs/012-thing/plan.md", f"# Plan\n\nNorm: `{CONTRACT}`. Implements C42.\n")
    assert _gate(out).returncode == 1


def test_id_pattern_is_word_bounded(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-09-15-x.md").write_text("LINE1 and PRE-C77 and C-9 are not IDs.\n")
    assert _gate(out).returncode == 0


# --- seal + reference ---------------------------------------------------------------

def _round(out: Path):
    _write(out, f"{ROUND}/boards/S01-desktop-light.png", "png-bytes-1")
    _write(out, f"{ROUND}/boards/S01-desktop-dark.png", "png-bytes-2")
    _write(out, f"{ROUND}/README.md", "# round 1\n")


def test_seal_and_verify(render, tmp_path):
    out = _render(render, tmp_path)
    _write(out, CONTRACT, CONTRACT_TEXT)
    _round(out)
    r = _seal(out, "--seal", ROUND, "--dep", CONTRACT)
    assert r.returncode == 0, r.stderr
    assert "sealed 3 file(s) + 1 external dependency" in r.stdout
    manifest = json.loads((out / ROUND / "manifest.json").read_text())
    assert set(manifest["files"]) == {"boards/S01-desktop-light.png", "boards/S01-desktop-dark.png", "README.md"}
    assert manifest["external"] == {CONTRACT: _sha(out / CONTRACT)}
    seal_hex = (out / ROUND / "manifest.sha256").read_text().strip()
    assert seal_hex == hashlib.sha256((out / ROUND / "manifest.json").read_bytes()).hexdigest()
    assert _seal(out, "--verify", ROUND).returncode == 0
    # deterministic: sealing the same bytes again yields the same seal
    _seal(out, "--seal", ROUND, "--dep", CONTRACT)
    assert (out / ROUND / "manifest.sha256").read_text().strip() == seal_hex
    # an edited board: hard
    (out / ROUND / "boards/S01-desktop-light.png").write_text("tampered")
    r = _seal(out, "--verify", ROUND)
    assert r.returncode == 1 and "content differs" in r.stdout
    (out / ROUND / "boards/S01-desktop-light.png").write_text("png-bytes-1")
    # an undeclared new file: hard
    _write(out, f"{ROUND}/boards/S02-late.png", "x")
    r = _seal(out, "--verify", ROUND)
    assert r.returncode == 1 and "not in the seal" in r.stdout
    (out / ROUND / "boards/S02-late.png").unlink()
    # an edited manifest: hard
    (out / ROUND / "manifest.json").write_text("{}")
    assert _seal(out, "--verify", ROUND).returncode == 1
    _seal(out, "--seal", ROUND, "--dep", CONTRACT)
    # a drifted external dependency: exit 2, boards intact
    (out / CONTRACT).write_text(CONTRACT_TEXT + "\namended\n")
    r = _seal(out, "--verify", ROUND)
    assert r.returncode == 2 and "external drift" in r.stdout and "re-seal" in r.stdout
    # errors
    assert _seal(out, "--seal", ROUND, "--dep", "../etc/passwd").returncode == 1
    assert _seal(out, "--seal", "docs/design/concepts/nope").returncode == 1
    assert _seal(out, "--verify", "docs/design/concepts/nope").returncode == 1
    assert _seal(out).returncode == 2


def test_reference_binds_review_to_the_seal(render, tmp_path):
    out = _render(render, tmp_path)
    _round(out)
    _write(out, CONTRACT, CONTRACT_TEXT)
    assert _seal(out, "--seal", ROUND, "--dep", CONTRACT).returncode == 0
    seal_hex = (out / ROUND / "manifest.sha256").read_text().strip()
    _accepted(out, reference=ROUND)
    # review without the seal hash: a note, not red
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "does not name the seal" in r.stdout
    # review naming this seal: clean
    _write(out, REVIEW, f"# Review\n\nSeal reviewed: manifest.sha256 = `{seal_hex}`\n\n**Decision:** GO\n")
    r = _gate(out)
    assert r.returncode == 0 and "does not name the seal" not in r.stdout
    # review naming a different seal: the GO applies to other boards
    _write(out, REVIEW, f"# Review\n\nSeal: {'a' * 64}\n\nDecision: GO\n")
    r = _gate(out)
    assert r.returncode == 1 and "applies to different boards" in r.stdout
    _write(out, REVIEW, f"# Review\n\nSeal: {seal_hex}\n\nDecision: GO\n")
    # a board edited after the GO: hard
    (out / ROUND / "boards/S01-desktop-dark.png").write_text("retouched")
    r = _gate(out)
    assert r.returncode == 1 and "content differs from the seal" in r.stdout
    (out / ROUND / "boards/S01-desktop-dark.png").write_text("png-bytes-2")
    # the contract amended + re-pinned, boards untouched: external drift is a note
    c = out / CONTRACT
    c.write_text(CONTRACT_TEXT + "\n### C03 Amended\n")
    _accepted(out, reference=ROUND, pin=f"sha256:{_sha(c)}")
    _write(out, REVIEW, f"# Review\n\nSeal: {seal_hex}\n\nDecision: GO\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "rendered from an older dependency" in r.stdout
    # an unsealed reference folder: hard
    _accepted(out, reference="docs/design/concepts/web-round-2", pin=f"sha256:{_sha(c)}")
    _write(out, REVIEW, f"# Review\n\nSeal: {seal_hex}\n\nDecision: GO\n")
    (out / "docs/design/concepts/web-round-2").mkdir()
    r = _gate(out)
    assert r.returncode == 1 and "not sealed" in r.stdout


# --- in flight: a surface change must cite an ID ----------------------------------

def _git(out: Path, *args):
    return subprocess.run(["git", *args], cwd=out, capture_output=True, text=True, check=True)


def test_surface_change_without_cited_id_is_a_note(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, paths=["web/**"])
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "feat")
    _write(out, "web/src/composer.css", ".c{}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: composer")
    r = _gate(out)
    assert r.returncode == 0
    assert "touches 1 file(s) under the web surface" in r.stdout and "DoR R5" in r.stdout
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-09-15-composer.md").write_text("# Plan\n\ntier: 2\ndesign-contract: web\n\nImplements C01.\n")
    r = _gate(out)
    assert r.returncode == 0 and "touches 1 file(s)" not in r.stdout
    # a change outside the surface's paths says nothing
    (plans / "2026-09-15-composer.md").unlink()
    _write(out, "backend/api.py", "x = 1\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: api")
    _git(out, "checkout", "-q", "main")
    _git(out, "checkout", "-q", "-b", "feat2")
    _write(out, "backend/other.py", "x = 2\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: other")
    assert "under the web surface" not in _gate(out).stdout


# --- review bundle names the governing contract ---------------------------------

def test_review_bundle_lists_contract_and_cited_ids(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    _git(out, "init", "-q", "-b", "main")
    _git(out, "config", "user.email", "t@t")
    _git(out, "config", "user.name", "t")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "feat")
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-09-15-composer.md").write_text("# Plan\n\ntier: 2\nissue: #9\ndesign-contract: web\n\nImplements C01, E1.\n")
    _write(out, "web/src/composer.css", ".c{}\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feat: composer")
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"),
                        "--base", "main", "--skip-preflight"],
                       cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "Design contracts governing this change" in r.stdout
    assert f"**web**: `{CONTRACT}` (draft, no sealed reference) — plan cites C01, E1" in r.stdout


# --- the docs bind it ------------------------------------------------------------------

def test_dor_dod_and_checklist_bind_the_contract(render, tmp_path):
    out = _render(render, tmp_path)
    dor = (out / "docs/process/definition-of-ready-and-done.md").read_text()
    assert "contract IDs" in dor and "design-contracts" in dor
    # v2.133 U2: one map per affected platform; trace IDs and per-surface ui-check rules both stay
    flat = " ".join(dor.split())
    assert "recorded a **UI reuse map** per affected platform before implementation" in flat
    assert "and cites applicable rule files in each due `ui-check.rules`" in flat
    assert "each surface's `ui-check` block names its `rules` files" not in flat  # `rules: n/a` stays valid
    assert "sealed reference board" in dor
    rc = (out / "docs/process/review-checklist.md").read_text()
    assert "sealed reference board" in rc
    rules = (out / "docs/process/mandatory-rules.md").read_text()
    assert "design-contracts" in rules
    assert "docs/process/modules/design-contracts.md" in (out / "CLAUDE.md").read_text()


def test_verify_reads_a_render_kits_own_manifest_shape(render, tmp_path):
    # a project's freezer writes files as [{path, sha256}] and dependencies
    # as folder-relative `../..` paths — the same seal formula; verify reads it
    out = _render(render, tmp_path)
    _write(out, CONTRACT, CONTRACT_TEXT)
    _round(out)
    rdir = out / ROUND
    manifest = {"format": 1, "generatedAt": "2026-09-14T07:40:14.008Z",
                "files": [{"path": p, "sha256": _sha(rdir / p)} for p in
                          ("README.md", "boards/S01-desktop-dark.png", "boards/S01-desktop-light.png")],
                "externalDependencies": [{"path": "../../web-contract.md", "sha256": _sha(out / CONTRACT)}]}
    text = json.dumps(manifest, indent=2) + "\n"
    (rdir / "manifest.json").write_text(text)
    (rdir / "manifest.sha256").write_text(hashlib.sha256(text.encode()).hexdigest() + "  manifest.json\n")
    assert _seal(out, "--verify", ROUND).returncode == 0
    (out / CONTRACT).write_text(CONTRACT_TEXT + "\namended\n")
    r = _seal(out, "--verify", ROUND)
    assert r.returncode == 2 and "../../web-contract.md: changed" in r.stdout
    (rdir / "boards/S01-desktop-dark.png").write_text("x")
    assert _seal(out, "--verify", ROUND).returncode == 1


def test_unbound_plan_is_a_note_and_binding_decides_the_norm(render, tmp_path):
    # ID families are shared across surfaces: an iOS plan's E1 must not be
    # judged against the web contract. A plan names the contract it means.
    out = _render(render, tmp_path)
    _entry(out)
    _ios_contract(out)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    p = plans / "2026-09-15-composer.md"
    p.write_text("# Plan\n\ntier: 2\n\nImplements E7.\n")  # unbound: web has no E7
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "names no design contract" in r.stdout and "design-contract: ios|web" in r.stdout
    p.write_text("# Plan\n\ntier: 2\ndesign-contract: ios\n\nImplements E7.\n")
    r = _gate(out)
    assert r.returncode == 0 and "names no design contract" not in r.stdout
    p.write_text("# Plan\n\ntier: 2\ndesign-contract: web\n\nImplements E7.\n")
    r = _gate(out)
    assert r.returncode == 1 and "cites web design-contract ID E7" in r.stdout
    assert "ios design-contract" not in r.stdout


def _ios_contract(out: Path) -> None:
    ios = _write(out, IOS_CONTRACT, "# iOS\n\n### C01 Composer\n\n### E7 overlay\n")
    _write(out, f"{REG}/ios.json", json.dumps({"surface": "ios", "contract": IOS_CONTRACT,
                                              "status": "draft", "pin": f"sha256:{_sha(ios)}",
                                              "id_prefixes": ["C", "E"]}))


def _trace_bundle(out: Path) -> str:
    _commit(out)
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"),
                        "--base", "main", "--skip-preflight"], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    return r.stdout


def _surface_line(bundle: str, surface: str) -> str:
    return next(line for line in bundle.splitlines() if line.startswith(f"- **{surface}**:"))


def test_surface_sections_assign_overlapping_ids_to_the_gate_and_bundle(render, tmp_path):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _ios_contract(out)
    _plan(out, "design-contract: web\ndesign-contract: ios\n\n## Design Contract Trace\n\n"
               "### Surface: web\n\n#### Interactions\n\nC01 and E1.\n\n"
               "### Surface: `iOS`\n\nC01 and E7.\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    bundle = _trace_bundle(out)
    assert _surface_line(bundle, "web").endswith("plan cites C01, E1")
    assert _surface_line(bundle, "ios").endswith("plan cites C01, E7")


def test_surface_section_can_bind_from_a_punctuated_declaration(render, tmp_path):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _ios_contract(out)
    _plan(out, "design-contract: web\ndesign-contract: `ios`, for iPhone.\n\n## Design Contract Trace\n\n"
               "### Surface: web\n\nE1.\n\n### Surface: ios\n\nE7.\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    bundle = _trace_bundle(out)
    assert _surface_line(bundle, "ios").endswith("plan cites E7")
    assert _surface_line(bundle, "web").endswith("plan cites E1")


def test_punctuated_surface_declaration_prefers_the_exact_registered_name(render, tmp_path):
    out = _repo(render, tmp_path)
    another = "docs/design/secondary-contract.md"
    contract = _write(out, another, "# Secondary web\n\n### E9 Overlay\n")
    _write(out, f"{REG}/web..json", json.dumps({
        "surface": "web.", "contract": another, "status": "draft",
        "pin": f"sha256:{_sha(contract)}", "id_prefixes": ["E"],
    }))
    _plan(out, "design-contract: `web.`, with this wording.\n\n## Design Contract Trace\n\n"
               "### Surface: web.\n\nE9.\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    bundle = _trace_bundle(out)
    assert _surface_line(bundle, "web.").endswith("plan cites E9")
    assert _surface_line(bundle, "web").endswith("no ID cited by an active plan")


@pytest.mark.parametrize("ident", ["E7", "E99"])
def test_wrong_id_in_the_web_section_is_red_even_with_two_contracts(render, tmp_path, ident):
    out = _repo(render, tmp_path)
    _ios_contract(out)
    _plan(out, "design-contract: web\ndesign-contract: ios\n\n## Design Contract Trace\n\n"
               f"### Surface: web\n\n{ident}.\n")
    r = _gate(out)
    assert r.returncode == 1, r.stdout
    assert len(_hard(r)) == 1 and f"cites web design-contract ID {ident}" in _hard(r)[0], r.stdout
    bundle = _trace_bundle(out)
    assert _surface_line(bundle, "web").endswith(f"plan cites {ident}")
    assert _surface_line(bundle, "ios").endswith("no ID cited by an active plan")


def test_scoped_id_from_a_different_family_is_still_checked(render, tmp_path):
    out = _repo(render, tmp_path)
    _ios_contract(out)
    _plan(out, "design-contract: web\n\n## Design Contract Trace\n\n"
               f"### Surface: ios\n\nFollowing `{IOS_CONTRACT}`. AX3.\n")
    r = _gate(out)
    assert r.returncode == 1 and "cites ios design-contract ID AX3" in "\n".join(_hard(r)), r.stdout
    bundle = _trace_bundle(out)
    assert _surface_line(bundle, "ios").endswith("plan cites AX3")
    assert _surface_line(bundle, "web").endswith("no ID cited by an active plan")


@pytest.mark.parametrize("surface,problem", [("tv", "unknown"), ("ios", "unbound")])
def test_unknown_or_unbound_surface_section_errors_in_gate_and_bundle(render, tmp_path, surface, problem):
    out = _repo(render, tmp_path)
    _ios_contract(out)
    _plan(out, f"design-contract: web\n\n## Design Contract Trace\n\n### Surface: {surface}\n\nE99.\n")
    r = _gate(out)
    diagnostic = f"Design Contract Trace names {problem} surface `{surface}`"
    assert r.returncode == 1 and diagnostic in "\n".join(_hard(r)), r.stdout
    assert "cites web design-contract ID E99" in "\n".join(_hard(r)), r.stdout
    assert diagnostic in _trace_bundle(out)


@pytest.mark.parametrize("body", [
    "E7.\n\n### Surface: ios\n\nC01.\n",
    "### Surface: ios\n\nC01.\n\n### Remaining work\n\nE7.\n",
    "### Surface: ios\n\nC01.\n\n## Implementation\n\nE7.\n",
    "### Surface: ios\n\nC01.\n\nImplementation\n--------------\n\nE7.\n",
    "```markdown\n### Surface: ios\n```\n\nE7.\n",
    "<!--\n### Surface: ios\n-->\n\nE7.\n",
])
def test_unscoped_ids_keep_the_legacy_checks(render, tmp_path, body):
    out = _repo(render, tmp_path)
    _ios_contract(out)
    _plan(out, "design-contract: web\ndesign-contract: ios\n\n## Design Contract Trace\n\n" + body)
    r = _gate(out)
    assert r.returncode == 1 and "cites web design-contract ID E7" in "\n".join(_hard(r)), r.stdout
    bundle = _trace_bundle(out)
    assert _surface_line(bundle, "web").endswith("E7")
    assert _surface_line(bundle, "ios").endswith("E7")


def test_legacy_multi_contract_plan_with_ordinary_headings_keeps_its_bundle(render, tmp_path):
    out = _repo(render, tmp_path)
    _ios_contract(out)
    _plan(out, "design-contract: web\ndesign-contract: ios\n\n## Design Contract Trace\n\n"
               "### Composition\n\nC01.\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    bundle = _trace_bundle(out)
    assert _surface_line(bundle, "web").endswith("plan cites C01")
    assert _surface_line(bundle, "ios").endswith("plan cites C01")


def test_case_only_surface_names_keep_legacy_path_bindings_and_are_ambiguous_when_scoped(render, tmp_path):
    out = _repo(render, tmp_path)
    another = "docs/design/secondary-contract.md"
    contract = _write(out, another, "# Secondary web\n\n### E9 Overlay\n")
    _write(out, f"{REG}/Web.json", json.dumps({
        "surface": "Web", "contract": another, "status": "draft",
        "pin": f"sha256:{_sha(contract)}", "id_prefixes": ["E"],
    }))
    _plan(out, f"Norm `{CONTRACT}`: E1.\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    bundle = _trace_bundle(out)
    assert _surface_line(bundle, "web").endswith("plan cites E1")
    assert _surface_line(bundle, "Web").endswith("no ID cited by an active plan")

    _plan(out, f"Norm `{another}`: E1.\n")
    r = _gate(out)
    assert r.returncode == 1 and "cites Web design-contract ID E1" in "\n".join(_hard(r)), r.stdout

    _plan(out, f"Norm `{CONTRACT}`.\n\n## Design Contract Trace\n\n### Surface: web\n\nE1.\n")
    r = _gate(out)
    message = "Design Contract Trace names ambiguous surface `web`"
    assert r.returncode == 1 and message in "\n".join(_hard(r)), r.stdout
    bundle = _trace_bundle(out)
    assert any(message in line and CONTRACT in line and another in line for line in bundle.splitlines()), bundle


@pytest.mark.parametrize("quotation", [
    "```markdown\ndesign-contract: ios\n```",
    f"<!--\nNorm: `{IOS_CONTRACT}`\n-->",
])
def test_surface_sections_require_visible_bindings(render, tmp_path, quotation):
    out = _repo(render, tmp_path)
    _ios_contract(out)
    _plan(out, f"design-contract: web\n\n{quotation}\n\n## Design Contract Trace\n\n"
               "### Surface: ios\n\nC01.\n")
    r = _gate(out)
    assert r.returncode == 1 and "names unbound surface `ios`" in "\n".join(_hard(r)), r.stdout
    assert "names unbound surface `ios`" in _trace_bundle(out)


def test_a_scope_name_alone_cannot_bind_a_contract_path(render, tmp_path):
    out = _repo(render, tmp_path)
    contract = _write(out, "ios", "# iOS\n\n### C01 Composer\n")
    _write(out, f"{REG}/ios.json", json.dumps({
        "surface": "ios", "contract": "ios", "status": "draft",
        "pin": f"sha256:{_sha(contract)}", "id_prefixes": ["C"],
    }))
    _plan(out, "## Design Contract Trace\n\n### Surface: ios\n\nC01.\n")
    r = _gate(out)
    assert r.returncode == 1 and "names unbound surface `ios`" in "\n".join(_hard(r)), r.stdout


def test_na_cannot_accompany_a_surface_section_bound_by_path(render, tmp_path):
    out = _repo(render, tmp_path)
    _plan(out, "design-contract: n/a — backend\n\n## Design Contract Trace\n\n"
               f"### Surface: web\n\nFollowing `{CONTRACT}`. E1.\n")
    r = _gate(out)
    assert r.returncode == 1 and "mixes `design-contract: n/a` with named surface sections" in r.stdout


def test_surface_sections_leave_the_bundle_unchanged_without_the_module(render, tmp_path):
    out = render(tmp_path, {"project_name": "d"})
    _git(out, "init", "-q", "-b", "main")
    _commit(out, "base")
    _git(out, "checkout", "-q", "-b", "feature")
    _plan(out, "## Design Contract Trace\n\n### Surface: tv\n\nE99.\n")
    bundle = _trace_bundle(out)
    assert "Design contracts governing this change" not in bundle
    assert "unknown surface" not in bundle


def test_zero_padding_does_not_split_an_id(render, tmp_path):
    out = _render(render, tmp_path)
    c = _write(out, CONTRACT, CONTRACT_TEXT + "\n### C01 Composer (again, as C1)\n")
    _entry(out, pin=f"sha256:{_sha(c)}")
    r = _gate(out)
    assert r.returncode == 1 and "ID C01 is defined by 2 headings" in r.stdout
    _write(out, CONTRACT, CONTRACT_TEXT)
    _entry(out)
    plans = out / ".process-work/plans"
    plans.mkdir(parents=True, exist_ok=True)
    (plans / "2026-09-15-x.md").write_text("# Plan\n\ndesign-contract: web\n\nImplements C1 and C2 (P4 delta C1–C2).\n")
    assert _gate(out).returncode == 0


def test_review_reading_is_strict_about_decisions_and_seals(render, tmp_path):
    out = _render(render, tmp_path)
    # a fenced example does not decide; the last decision line stands
    _accepted(out)
    _write(out, REVIEW, "# R\n\n```\nDecision: GO\n```\n\nDecision: NO GO\n")
    r = _gate(out)
    assert r.returncode == 1 and "did not clear it" in r.stdout
    _write(out, REVIEW, "# R\n\nDecision: GO/NO-GO meeting on Friday\n")
    r = _gate(out)
    assert r.returncode == 1 and "records no decision line" in r.stdout
    # a review-artifact digest is not "a different seal": only a labelled seal line counts
    _round(out)
    _write(out, CONTRACT, CONTRACT_TEXT)
    assert _seal(out, "--seal", ROUND, "--dep", CONTRACT).returncode == 0
    seal_hex = (out / ROUND / "manifest.sha256").read_text().strip()
    _accepted(out, reference=ROUND)
    _write(out, REVIEW, f"# R\n\nArtifact digest: {'6' * 64}\n\nDecision: GO\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "does not name the seal" in r.stdout
    _write(out, REVIEW, f"# R\n\nArtifact digest: {'6' * 64}\nmanifest.sha256: {seal_hex}\n\nDecision: GO\n")
    r = _gate(out)
    assert r.returncode == 0 and "does not name the seal" not in r.stdout


def test_subheading_mentioning_an_id_is_not_a_second_definition(render, tmp_path):
    out = _render(render, tmp_path)
    c = _write(out, CONTRACT, CONTRACT_TEXT + "\n#### Notes on C01 spacing\n\n```\n### C01 quoted example\n```\n")
    _entry(out, pin=f"sha256:{_sha(c)}")
    assert _gate(out).returncode == 0


def test_nested_manifest_names_are_content(render, tmp_path):
    out = _render(render, tmp_path)
    _write(out, CONTRACT, CONTRACT_TEXT)
    _round(out)
    _write(out, f"{ROUND}/boards/sub/manifest.json", "{}")
    assert _seal(out, "--seal", ROUND).returncode == 0
    _write(out, f"{ROUND}/boards/sub/manifest.json", "{\"edited\": 1}")
    r = _seal(out, "--verify", ROUND)
    assert r.returncode == 1 and "content differs" in r.stdout
    _write(out, f"{ROUND}/boards/sub/manifest.sha256", "x")
    assert "not in the seal" in _seal(out, "--verify", ROUND).stdout


def test_notes_only_cite_the_current_seal_or_explicit_history(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out)
    _write(out, ROUND + '/board.svg', '<svg/>\n')
    assert _seal(out, '--seal', ROUND, '--dep', CONTRACT).returncode == 0
    current = (out / ROUND / 'manifest.sha256').read_text().split()[0]
    _entry(out, reference=ROUND, notes='manifest.sha256 = ' + 'f' * 64)
    r = _gate(out)
    assert r.returncode == 1 and 'notes' in r.stdout and 'historical' in r.stdout
    _entry(out, reference=ROUND, notes=f'Current manifest.sha256 = {current[:12]}')
    assert _gate(out).returncode == 0
    _entry(out, reference=ROUND, notes='historical manifest.sha256 = ' + 'f' * 64)
    assert _gate(out).returncode == 0


def test_a_notes_sidecar_is_read_with_the_entry_and_merges_by_union(render, tmp_path):
    """Kenni #2588: amendments go into `<surface>.notes.md` as whole lines — two
    branches appending to it merge without a conflict; the gate reads both texts."""
    out = _render(render, tmp_path)
    _entry(out)
    _write(out, ROUND + '/board.svg', '<svg/>\n')
    assert _seal(out, '--seal', ROUND, '--dep', CONTRACT).returncode == 0
    _entry(out, reference=ROUND, notes='Plain prose.')
    assert _gate(out).returncode == 0  # no sidecar: no finding
    _write(out, f"{REG}/web.notes.md", "2026-10-15: amended, manifest.sha256 = " + "f" * 64 + "\n")
    r = _gate(out)
    assert r.returncode == 1 and 'notes' in r.stdout and 'historical' in r.stdout
    _write(out, f"{REG}/web.notes.md", "2026-10-15: historical manifest.sha256 = " + "f" * 64 + "\n")
    assert _gate(out).returncode == 0
    assert "*.notes.md merge=union" in (out / REG / ".gitattributes").read_text()
    assert "/inbox.md merge=union" in (out / ".process-work/.gitattributes").read_text()


# --- declaring the contract (#248, downstream Kenni #1914): opt-in duty ----------

DECL = "docs/process/design-contract-declaration.local.json"
PLAN = ".process-work/plans/2026-10-15-77-widget.md"


def _git(out: Path, *args: str) -> str:
    return subprocess.run(["git", "-C", str(out), "-c", "user.email=t@t", "-c", "user.name=t", *args],
                          capture_output=True, text=True, check=True).stdout.strip()


def _declared_repo(render, tmp_path, rule: dict | None = None) -> Path:
    """main carries the duty (or none) and a draft `web` contract; work goes on `feature`."""
    out = _render(render, tmp_path)
    _entry(out)
    if rule is not None:
        _write(out, DECL, json.dumps(rule))
    _git(out, "init", "-q", "-b", "main")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "base")
    _git(out, "checkout", "-q", "-b", "feature")
    return out


def _plan(out: Path, body: str, rel: str = PLAN, *, commit_day: str | None = None) -> None:
    _write(out, rel, "# Plan\n\ntier: 2\nissue: #77\n\n" + body)
    if commit_day:
        _git(out, "add", "-A")
        env = {**os.environ, "GIT_AUTHOR_DATE": f"{commit_day}T12:00:00", "GIT_COMMITTER_DATE": f"{commit_day}T12:00:00"}
        subprocess.run(["git", "-C", str(out), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                        "-m", "plan"], env=env, check=True)


@pytest.mark.parametrize("body,needle", [
    ("", "no `design-contract:` line"),
    ("design-contract: n/a\n", "without a reason"),
    ("design-contract: mobile\n", "unknown design contract `mobile`"),
    ("design-contract: web\n", "`## Design Contract Trace` is missing or empty"),
    ("design-contract: web\n\n## Design Contract Trace\n\n## Next\n", "missing or empty"),
])
def test_under_the_duty_a_plan_states_its_contract(render, tmp_path, body, needle):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _plan(out, body)
    r = _gate(out)
    assert r.returncode == 1 and needle in r.stdout, r.stdout


@pytest.mark.parametrize("body", ["design-contract: n/a — no screen changes\n",
                                  "design-contract: web\n\n## Design Contract Trace\n\nS01 header, C02 pill.\n"])
def test_a_stated_contract_satisfies_the_duty(render, tmp_path, body):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _plan(out, body)
    assert _gate(out).returncode == 0, _gate(out).stdout


@pytest.mark.parametrize("design_lines,problem", [
    ("design-contract: web\ndesign-contract: ioss", "unknown design contract `ioss`"),
    ("design-contract: web\ndesign-contract: ioss. No fallback.", "unknown design contract `ioss.`"),
    ("design-contract: web\ndesign-contract: n/a", "without a reason"),
    ("design-contract: web\ndesign-contract: n/a — backend", "mixes"),
    ("design-contract: n/a — backend\ndesign-contract: web", "mixes"),
    ("design-contract: web\n<!--\ndesign-contract: ioss\n-->", None),
])
def test_declaration_duty_checks_all_visible_contract_lines(render, tmp_path, design_lines, problem):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _plan(out, f"{design_lines}\n\n## Design Contract Trace\n\nC01.\n")
    r = _gate(out)
    if problem:
        assert r.returncode == 1 and problem in "\n".join(_hard(r)), r.stdout
    else:
        assert r.returncode == 0, r.stdout


@pytest.mark.parametrize("punctuation", [".", ","])
def test_declaration_duty_accepts_a_repeated_known_surface_in_trace_prose(render, tmp_path, punctuation):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _plan(out, "design-contract: web\n\n## Design Contract Trace\n\n"
               f"design-contract: web{punctuation} C01 follows the composer role.\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_without_the_duty_nothing_changes(render, tmp_path):
    out = _declared_repo(render, tmp_path)
    _plan(out, "")  # no line at all: fine, as before
    assert _gate(out).returncode == 0


def test_a_plan_from_before_the_day_is_a_note_and_a_backdated_name_proves_nothing(render, tmp_path):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _git(out, "checkout", "-q", "main")
    _plan(out, "", rel=".process-work/plans/2026-09-01-old.md", commit_day="2026-09-02")
    _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "--no-edit", "main")
    r = _gate(out)
    assert r.returncode == 0 and "predate the declaration duty" in r.stdout, r.stdout
    # a plan named for an old day but added now is bound
    _plan(out, "", rel=".process-work/plans/2026-08-01-backdated.md")
    r = _gate(out)
    assert r.returncode == 1 and "2026-08-01-backdated.md: no `design-contract:` line" in r.stdout, r.stdout


def test_a_shallow_clone_does_not_date_old_plans_by_its_boundary(render, tmp_path):
    """#252: in a shallow clone the boundary commit looks like the add of every file it
    holds — an old plan read as added on the clone's day and was refused. Its age is
    unknown there: a note naming the remedy, never a refusal; the full clone judges."""
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _git(out, "checkout", "-q", "main")
    _plan(out, "", rel=".process-work/plans/2026-09-01-old.md", commit_day="2026-09-02")
    _write(out, "later.txt", "x\n")
    _git(out, "add", "-A")
    env = {**os.environ, "GIT_AUTHOR_DATE": "2026-10-05T12:00:00", "GIT_COMMITTER_DATE": "2026-10-05T12:00:00"}
    subprocess.run(["git", "-C", str(out), "-c", "user.email=t@t", "-c", "user.name=t", "commit", "-q",
                    "-m", "later"], env=env, check=True)
    shallow = tmp_path / "shallow"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", "main", f"file://{out}", str(shallow)],
                   check=True)
    assert (shallow / ".git/shallow").is_file()
    r = _gate(shallow)
    assert r.returncode == 0, r.stdout
    assert "beyond this shallow clone's history" in r.stdout and "2026-09-01-old.md" in r.stdout, r.stdout
    assert "git fetch --unshallow" in r.stdout
    # the full clone of the same history still dates it by its real first commit
    full = tmp_path / "full"
    subprocess.run(["git", "clone", "-q", "--branch", "main", f"file://{out}", str(full)], check=True)
    r = _gate(full)
    assert r.returncode == 0 and "predate the declaration duty" in r.stdout, r.stdout
    assert "shallow" not in r.stdout


def test_a_shallow_clone_still_binds_a_plan_main_never_had(render, tmp_path):
    """Refute v2.75 r3: a depth-1 clone of a branch cuts off the fork point too, and the
    branch's own new plan read as "age unknown". Main is fetched and lacks the plan:
    it is the branch's, bound. Without any integration ref the age stays unknown (#252)."""
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _plan(out, "", commit_day="2026-10-10")
    both = tmp_path / "both"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--no-single-branch", "--branch", "feature",
                    f"file://{out}", str(both)], check=True)
    _git(both, "remote", "set-head", "origin", "main")  # a real remote's default branch
    r = _gate(both)
    assert r.returncode == 1 and "no `design-contract:` line" in r.stdout, r.stdout
    alone = tmp_path / "alone"
    subprocess.run(["git", "clone", "-q", "--depth", "1", "--branch", "feature", f"file://{out}", str(alone)],
                   check=True)
    r = _gate(alone)
    assert r.returncode == 0 and "beyond this shallow clone's history" in r.stdout, r.stdout


def test_a_backdated_commit_on_the_branch_is_still_bound(render, tmp_path):
    """Refute v2.74: an author date before the day grandfathered a plan this branch adds."""
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _plan(out, "", rel=".process-work/plans/2026-01-01-sneaky.md", commit_day="2026-01-01")
    r = _gate(out)
    assert r.returncode == 1 and "sneaky.md: no `design-contract:` line" in r.stdout, r.stdout


@pytest.mark.parametrize("body,ok", [
    ("design-contract: `web`\n\n## Design Contract Trace\n\nS01.\n", True),
    ("design-contract: Web\n\n## Design Contract Trace\n\nS01.\n", True),
    ("design-contract: n/a:\n", False),
    ("- step\n\n  ```\n  design-contract: n/a — example only\n  ```\n", False),
    ("    ```\n    design-contract: n/a — indented example\n    ```\n", False),
    ("````\nx\n`````\n\ndesign-contract: n/a — real one after a longer close\n", True),
])
def test_the_declaration_is_read_as_binding_and_fences_are(render, tmp_path, body, ok):
    """Refute v2.74: one reader for the line (as `bound_to`), fences as the review gate reads them."""
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _plan(out, body)
    r = _gate(out)
    assert (r.returncode == 0) is ok, r.stdout


def test_spec_plans_bind_above_the_spec_number(render, tmp_path):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01", "spec_above": 5})
    _plan(out, "", rel="specs/0005-old/plan.md")
    assert _gate(out).returncode == 0
    _plan(out, "", rel="specs/0006-new/plan.md")
    r = _gate(out)
    assert r.returncode == 1 and "specs/0006-new/plan.md" in r.stdout, r.stdout


def test_a_branch_cannot_lift_the_duty_for_itself(render, tmp_path):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _git(out, "rm", "-q", DECL)
    _git(out, "commit", "-q", "-m", "chore: drop the duty")
    _plan(out, "")
    r = _gate(out)
    assert r.returncode == 1 and "no `design-contract:` line" in r.stdout, r.stdout  # the fork point has it


def test_a_malformed_duty_is_named(render, tmp_path):
    out = _declared_repo(render, tmp_path, {"from": "October"})
    r = _gate(out)
    assert r.returncode == 1 and 'needs "from": "YYYY-MM-DD"' in r.stdout, r.stdout


def test_the_duty_file_is_no_registry_entry(render, tmp_path):
    """Plan review v2.74: inside the registry folder it would be read as a broken surface."""
    out = _render(render, tmp_path)
    _write(out, DECL, json.dumps({"from": "2026-10-01"}))
    r = _gate(out)
    assert r.returncode == 0 and "no design contracts yet" in r.stdout, r.stdout


def test_an_ambiguous_fork_point_does_not_crash_a_project_without_the_duty(render, tmp_path):
    """Refute v2.74: `merge_base` raised before the opt-in file was even read."""
    out = _declared_repo(render, tmp_path)
    _write(out, "f0.txt", "x\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feature work")
    _git(out, "checkout", "-q", "main")
    _write(out, "m.txt", "m\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "main moves")
    _git(out, "merge", "-q", "--no-edit", "feature")
    _git(out, "checkout", "-q", "feature")
    _write(out, "f.txt", "f\n")
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "-m", "feature moves")
    _git(out, "merge", "-q", "--no-edit", "main~1")
    r = _gate(out)
    assert "Traceback" not in r.stderr and r.returncode == 0, r.stderr + r.stdout


def test_a_renamed_old_plan_keeps_its_age(render, tmp_path):
    """Delta review v2.74: a plan from before the day, renamed on the branch, became bound."""
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _git(out, "checkout", "-q", "main")
    _plan(out, "", rel=".process-work/plans/2026-09-01-old.md", commit_day="2026-09-02")
    _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "--no-edit", "main")
    _git(out, "mv", ".process-work/plans/2026-09-01-old.md", ".process-work/plans/2026-09-01-old-renamed.md")
    _git(out, "commit", "-q", "-m", "rename")
    r = _gate(out)
    assert r.returncode == 0 and "predate the declaration duty" in r.stdout, r.stdout


def test_a_renamed_and_rewritten_old_plan_is_new(render, tmp_path):
    """Delta round 3: an old plan renamed and given another issue lent its age to new work."""
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _git(out, "checkout", "-q", "main")
    _plan(out, "", rel=".process-work/plans/2026-09-01-old.md", commit_day="2026-09-02")
    _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "--no-edit", "main")
    _git(out, "mv", ".process-work/plans/2026-09-01-old.md", ".process-work/plans/2026-10-15-new.md")
    path = out / ".process-work/plans/2026-10-15-new.md"
    path.write_text(path.read_text().replace("#77", "#99"))
    _git(out, "commit", "-qam", "new work in an old file")
    r = _gate(out)
    assert r.returncode == 1 and "2026-10-15-new.md: no `design-contract:` line" in r.stdout, r.stdout


def test_an_old_plan_edited_in_place_keeps_its_age(render, tmp_path):
    """Delta round 3: editing an old plan's issue line made it bound."""
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _git(out, "checkout", "-q", "main")
    _plan(out, "", rel=".process-work/plans/2026-09-01-old.md", commit_day="2026-09-02")
    _git(out, "checkout", "-q", "feature")
    _git(out, "merge", "-q", "--no-edit", "main")
    path = out / ".process-work/plans/2026-09-01-old.md"
    path.write_text(path.read_text().replace("#77", "#78"))
    _git(out, "commit", "-qam", "edit")
    r = _gate(out)
    assert r.returncode == 0 and "predate the declaration duty" in r.stdout, r.stdout


def test_a_legacy_norm_is_declarable_with_one_note(render, tmp_path):
    """#257: a norm older than the registry has no ADR and no GO. `legacy` registers it
    without claiming either: one note instead of draft, pin and ID notes."""
    out = _render(render, tmp_path)
    _entry(out, status="legacy", pin="legacy-v3", id_prefixes=["DNA-"])
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    notes = [ln for ln in r.stdout.splitlines() if "web.json" in ln]
    assert len(notes) == 1 and "legacy norm" in notes[0], r.stdout


def test_a_legacy_norm_still_checks_the_ids_plans_cite(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, status="legacy", pin="legacy-v3")
    _write(out, ".process-work/plans/2026-10-19-x.md",
           f"# Plan\n\ntier: 2\n\nFollows {CONTRACT}: S99 header.\n")
    r = _gate(out)
    assert r.returncode == 1 and "S99" in r.stdout, r.stdout


# --- v2.93 B5: the unfilled template line is no decision -----------------------------

def test_the_unfilled_template_decision_line_is_no_decision(render, tmp_path):
    out = _render(render, tmp_path)
    _accepted(out, decision="GO | GO with conditions | NO GO")
    r = _gate(out)
    assert r.returncode == 1 and "records no decision line" in r.stdout, r.stdout
    _write(out, REVIEW, "# R\n\n**Decision:** GO with conditions\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout  # guard: with conditions is still a GO
    _write(out, REVIEW, "# R\n\nDecision: GO\n\nDecision: NO GO\n\nDecision: GO\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout  # guard: the last decision stands


def test_a_table_after_a_later_no_go_keeps_it_the_decision(render, tmp_path):
    # refute v2.93: `(?!\s*\|)` read across the newline, so a NO GO before a table vanished
    out = _render(render, tmp_path)
    _accepted(out)
    _write(out, REVIEW, "# R\n\n## Runde 1\n\n**Decision:** GO\n\n## Runde 2\n\n**Decision:** NO GO\n\n"
                        "| Kriterium | Gewicht |\n|---|---|\n| a | 20 |\n")
    r = _gate(out)
    assert r.returncode == 1 and "NO GO" in r.stdout, r.stdout
    _write(out, REVIEW, "# R\n\n**Decision:** GO\n\n| a | b |\n|---|---|\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout  # guard: a GO with a table after it is a decision


@pytest.mark.parametrize("line", ["GO / NO GO", "GO or NO GO", "GO, GO with conditions, NO GO",
                                  "GO | GO with conditions | NO GO"])
def test_an_unfilled_choice_is_no_decision(render, tmp_path, line):
    out = _render(render, tmp_path)
    _accepted(out, decision=line)
    r = _gate(out)
    assert r.returncode == 1 and "records no decision line" in r.stdout, r.stdout


def test_a_no_go_with_blockers_after_a_bar_stays_no_go(render, tmp_path):
    out = _render(render, tmp_path)
    _accepted(out)
    _write(out, REVIEW, "# R\n\nDecision: GO\n\n**Decision:** NO GO | Blocker F1, F2\n")
    r = _gate(out)
    assert r.returncode == 1 and "NO GO" in r.stdout, r.stdout


def test_a_go_in_an_html_comment_is_no_decision(render, tmp_path):
    out = _render(render, tmp_path)
    _accepted(out)
    _write(out, REVIEW, "# R\n\nDecision: NO GO\n\n<!--\nDecision: GO\n-->\n")
    r = _gate(out)
    assert r.returncode == 1 and "NO GO" in r.stdout, r.stdout


def test_a_contract_id_only_in_a_decision_line_is_not_defined(render, tmp_path):
    out = _render(render, tmp_path)
    c = _write(out, CONTRACT, CONTRACT_TEXT + "\n## 9. Decisions\n\n"
               "- DECISION 2026-11-09 owner D7: S3 entfällt — kein Platz\n")
    _entry(out, pin=f"sha256:{_sha(c)}")
    _write(out, ".process-work/plans/2026-11-09-x.md", "# Plan\n\ntier: 2\ndesign-contract: web\n\nImplements S3.\n")
    r = _gate(out)
    assert r.returncode == 1 and "cites web design-contract ID S3" in r.stdout, r.stdout


# --- v2.93 B1/B2: states.json in the round, required once a push touches it -----------

BOARD = "boards/S01-desktop-light.png"
STATES_REL = f"{ROUND}/states.json"


def _states(**over) -> dict:
    data = {
        "schema_version": 1,
        "surfaces": ["web"],
        "viewports": [{"id": "phone", "width": 402, "height": 874},
                      {"id": "standard", "width": 1280, "height": 800}],
        "themes": ["light", "dark"],
        "variants": ["ax3"],
        "elements": [{"id": "btn", "owner": "rs/Button", "role": "main"}],
        "views": [{"id": "shell-open", "elements": ["btn"],
                   "states": [{"id": "default", "viewports": ["phone", "standard"],
                               "themes": ["light", "dark"], "variants": ["ax3"], "boards": [BOARD]}],
                   "not_applicable": {"offline": "die Shell hat keinen eigenen Netzzustand"}}],
    }
    data.update(over)
    return data


def _commit(out: Path, msg: str = "work") -> None:
    _git(out, "add", "-A")
    _git(out, "commit", "-q", "--allow-empty", "-m", msg)


def _sealed(out: Path, states: dict | None = None, *, round_rel: str = ROUND) -> str:
    """Boards (and states.json) in the round, sealed against the contract; the seal hex."""
    if not (out / CONTRACT).exists():
        _write(out, CONTRACT, CONTRACT_TEXT)
    _write(out, f"{round_rel}/boards/S01-desktop-light.png", "png-bytes-1")
    _write(out, f"{round_rel}/boards/S01-desktop-dark.png", "png-bytes-2")
    _write(out, f"{round_rel}/README.md", "# round\n")
    if states is not None:
        _write(out, f"{round_rel}/states.json", json.dumps(states))
    r = _seal(out, "--seal", round_rel, "--dep", CONTRACT)
    assert r.returncode == 0, r.stderr
    return (out / round_rel / "manifest.sha256").read_text().split()[0]


def _go(out: Path, states: dict | None = None, *, seal_line: bool = True, **over) -> dict:
    """An accepted `web` entry on a sealed round with a GO review."""
    hexd = _sealed(out, states)
    _write(out, ADR, "# ADR-0009\n\n## Status\nAccepted\n")
    seal = f"Seal reviewed: manifest.sha256 = `{hexd}`\n\n" if seal_line else ""
    _write(out, REVIEW, f"# Review\n\n{seal}**Decision:** GO\n")
    return _entry(out, status="accepted", adr=ADR, review=REVIEW, reference=ROUND, **over)


def _repo(render, tmp_path, base=None, **mods) -> Path:
    """main holds what `base(out)` writes (a draft `web` entry without a round by default);
    work goes on `feature`."""
    out = _render(render, tmp_path, **mods)
    (base or _entry)(out)
    _git(out, "init", "-q", "-b", "main")
    _commit(out, "base")
    _git(out, "checkout", "-q", "-b", "feature")
    return out


def _hard(r) -> list[str]:
    return [ln for ln in r.stdout.splitlines() if ln.startswith("  - ")]


def test_a_valid_states_json_with_variants_is_green(render, tmp_path):
    out = _repo(render, tmp_path)
    _go(out, _states(_comment="Runde 1"))
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "states.json" not in r.stdout, r.stdout


@pytest.mark.parametrize("level", ["root", "viewports", "elements", "views", "states"])
def test_an_unknown_key_in_states_json_is_red_at_every_level(render, tmp_path, level):
    out = _repo(render, tmp_path)
    states = _states()
    target = {"root": states, "viewports": states["viewports"][0], "elements": states["elements"][0],
              "views": states["views"][0], "states": states["views"][0]["states"][0]}[level]
    target["colour"] = "red"
    _go(out, states)
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "unknown key(s) 'colour'" in r.stdout, r.stdout


@pytest.mark.parametrize("level", ["root", "viewports", "elements", "views", "states", "not_applicable"])
def test_a_comment_is_allowed_at_every_level(render, tmp_path, level):
    out = _repo(render, tmp_path)
    states = _states()
    view = states["views"][0]
    target = {"root": states, "viewports": states["viewports"][0], "elements": states["elements"][0],
              "views": view, "states": view["states"][0], "not_applicable": view["not_applicable"]}[level]
    target["_comment"] = "Notiz"
    _go(out, states)
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout


@pytest.mark.parametrize("axis,value,needle", [
    ("viewports", ["tablet"], "unknown viewport 'tablet'"),
    ("themes", ["sepia"], "unknown theme 'sepia'"),
    ("variants", ["ax5"], "unknown variant 'ax5'"),
    ("boards", ["boards/missing.png"], "board 'boards/missing.png' does not exist"),
    ("boards", ["../../../../outside.png"], "board '../../../../outside.png' does not exist"),
])
def test_a_state_names_only_what_the_round_has(render, tmp_path, axis, value, needle):
    out = _repo(render, tmp_path)
    _write(out, "outside.png", "x")
    states = _states()
    states["views"][0]["states"][0][axis] = value
    _go(out, states)
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and needle in r.stdout, r.stdout


@pytest.mark.parametrize("change,needle", [
    (lambda s: s.update(schema_version=2), "'schema_version' must be 1"),
    (lambda s: s.pop("schema_version"), "'schema_version' must be 1"),
    (lambda s: s.update(surfaces=[]), "'surfaces' must be a non-empty list"),
    (lambda s: s.update(stories=[]), "'stories' must be a non-empty list"),
    (lambda s: s.update(stories="n/a"), "'stories': `n/a` without a reason"),
    (lambda s: s.update(stories="n/a:  "), "'stories': `n/a` without a reason"),
    (lambda s: s.update(stories="DOC-US-001"), "'stories' must be a non-empty list"),
    (lambda s: s.update(views=[]), "'views' must be a non-empty list"),
    (lambda s: s["views"][0]["not_applicable"].update(offline=" "), "'offline' has no reason"),
    (lambda s: s["views"][0]["not_applicable"].update(default="doppelt"),
     "'default' is in `states` and in `not_applicable`"),
    (lambda s: s["views"].append(dict(s["views"][0])), "view 'shell-open' twice"),
])
def test_states_json_shape_errors_are_red(render, tmp_path, change, needle):
    out = _repo(render, tmp_path)
    states = _states()
    change(states)
    _go(out, states)
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and needle in r.stdout, r.stdout


@pytest.mark.parametrize("change,needle", [
    (lambda s: s["elements"].append({"id": "btn", "owner": "rs/Other"}), "element 'btn' twice"),
    (lambda s: s["elements"][0].update(owner=" "), "'owner' must be a non-empty string"),
    (lambda s: s["elements"][0].pop("owner"), "'owner' must be a non-empty string"),
    (lambda s: s["elements"][0].update(role=3), "'role' must be a string"),
    (lambda s: s["views"][0]["elements"].append("nav"), "names element 'nav'"),
])
def test_the_element_map_gives_each_element_one_owner(render, tmp_path, change, needle):
    out = _repo(render, tmp_path)
    states = _states()
    change(states)
    _go(out, states)
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and needle in r.stdout, r.stdout


def test_the_shipped_states_example_is_a_valid_states_json(render, tmp_path):
    """Guard: the seed a project copies into its round reads clean (its board exists)."""
    out = _render(render, tmp_path)
    example = json.loads((out / f"{REG}/templates/states.example.json").read_text())
    _write(out, STATES_REL, json.dumps(example))
    _write(out, f"{ROUND}/boards/shell-open-phone-light.png", "png")
    code = ("import sys; sys.path.insert(0, 'scripts/process'); from pathlib import Path; "
            "import check_design_contracts as dc; "
            f"data, problems = dc.load_states(Path('.').resolve(), Path('{ROUND}').resolve()); "
            "print(problems, data is not None)")
    r = subprocess.run([sys.executable, "-c", code], cwd=out, capture_output=True, text=True)
    assert r.stdout.strip() == "[] True", r.stdout + r.stderr
    assert "n/a: <reason>" in example["_comment"]


def test_an_element_without_role_is_fine(render, tmp_path):
    out = _repo(render, tmp_path)
    states = _states()
    del states["elements"][0]["role"]
    _go(out, states)
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout


# --- the state catalogue ---------------------------------------------------------------

def test_every_catalogue_state_is_rendered_or_not_applicable(render, tmp_path):
    out = _repo(render, tmp_path)
    _go(out, _states(), state_catalogue=["default", "offline"])
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    _go(out, _states(), state_catalogue=["default", "offline", "loading"])
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "view 'shell-open' has no state 'loading'" in r.stdout, r.stdout


@pytest.mark.parametrize("value,needle", [
    (5, "'state_catalogue' must be a list of state IDs or a repo path"),
    ({"default": 1}, "'state_catalogue' must be a list of state IDs or a repo path"),
    ([1, "default"], "'state_catalogue' must hold non-empty state IDs"),
    ("docs/design/missing.json", "'state_catalogue' docs/design/missing.json does not exist"),
    ("../outside.json", "'state_catalogue' path '../outside.json' escapes the repo root"),
    ("docs/design/catalogue-object.json", "must hold a JSON list of state IDs"),
])
def test_a_bad_state_catalogue_is_red(render, tmp_path, value, needle):
    out = _repo(render, tmp_path)
    _write(out, "docs/design/catalogue-object.json", json.dumps({"states": ["default"]}))
    _write(out.parent, "outside.json", json.dumps(["default"]))  # exists, yet outside the repo
    _go(out, _states(), state_catalogue=value)
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and needle in r.stdout, r.stdout


def test_a_catalogue_path_acts_like_the_list(render, tmp_path):
    out = _repo(render, tmp_path)
    _write(out, "docs/design/zustaende.json", json.dumps(["default", "loading"]))
    _go(out, _states(), state_catalogue="docs/design/zustaende.json")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "view 'shell-open' has no state 'loading'" in r.stdout, r.stdout


def test_two_entries_of_one_round_unite_their_catalogues(render, tmp_path):
    out = _repo(render, tmp_path)
    _go(out, _states(), state_catalogue=["default"])
    ios = json.loads((out / f"{REG}/web.json").read_text())
    ios.update(surface="ios", state_catalogue=["error"])
    _write(out, f"{REG}/ios.json", json.dumps(ios))
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "view 'shell-open' has no state 'error'" in r.stdout, r.stdout


def test_a_branch_cannot_drop_a_state_from_the_catalogue_for_its_own_go(render, tmp_path):
    def base(out):
        _write(out, "docs/design/zustaende.json", json.dumps(["default", "loading"]))
        _entry(out, state_catalogue="docs/design/zustaende.json")
    out = _repo(render, tmp_path, base)
    _write(out, "docs/design/zustaende.json", json.dumps(["default"]))
    _go(out, _states(), state_catalogue="docs/design/zustaende.json")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "view 'shell-open' has no state 'loading'" in r.stdout, r.stdout


def test_deleting_the_entry_that_carries_the_catalogue_drops_no_state(render, tmp_path):
    # DeepSeek review v2.93: the union read only the entries present today
    def base(out):
        _write(out, "docs/design/zustaende.json", json.dumps(["default", "loading"]))
        web = _entry(out, reference=ROUND)
        _write(out, f"{REG}/ios.json", json.dumps({**web, "surface": "ios",
                                                   "state_catalogue": "docs/design/zustaende.json"}))
    out = _repo(render, tmp_path, base)
    (out / f"{REG}/ios.json").unlink()
    _go(out, _states())
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "view 'shell-open' has no state 'loading'" in r.stdout, r.stdout


# --- the unknown-key note on the registry entry -----------------------------------------

def test_an_unknown_registry_key_is_a_note(render, tmp_path):
    out = _render(render, tmp_path)
    _entry(out, refrence=ROUND)
    r = _gate(out)
    assert r.returncode == 0 and "unknown key(s) 'refrence'" in r.stdout, r.stdout


def test_the_seed_keys_and_an_accepted_entry_raise_no_unknown_key_note(render, tmp_path):
    out = _render(render, tmp_path)
    seed = json.loads((out / f"{REG}/surface.example.json").read_text())
    extra = {k: v for k, v in seed.items() if k not in ("surface", "contract", "status", "pin", "id_prefixes",
                                                        "adr", "review", "reference")}
    _write(out, "docs/design/zustaende.json", json.dumps(["default"]))
    extra["state_catalogue"] = "docs/design/zustaende.json"
    _go(out, _states(), **extra)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "unknown key" not in r.stdout, r.stdout


# --- the duty: states.json once a push touches the round -------------------------------

def _round_without_states(out: Path, **entry) -> None:
    """main: a sealed round without states.json and a `web` entry as given."""
    _sealed(out)
    _write(out, ADR, "# ADR-0009\n\n## Status\nAccepted\n")
    _write(out, REVIEW, "# Review\n\n**Decision:** GO\n")
    _entry(out, **entry)


def _needs_states(r, why: str) -> None:
    assert r.returncode == 1, r.stdout
    hard = _hard(r)
    assert len(hard) == 1 and "has no states.json" in hard[0] and why in hard[0], r.stdout


def test_setting_the_reference_requires_states_json(render, tmp_path):
    out = _repo(render, tmp_path, lambda o: _round_without_states(o))
    _entry(out, reference=ROUND)
    _commit(out)
    _needs_states(_gate(out), "reference changed")


def test_draft_to_accepted_requires_states_json(render, tmp_path):
    out = _repo(render, tmp_path, lambda o: _round_without_states(o, reference=ROUND, adr=ADR, review=REVIEW))
    _entry(out, reference=ROUND, adr=ADR, review=REVIEW, status="accepted")
    _commit(out)
    _needs_states(_gate(out), "status became accepted")


def test_a_new_review_path_requires_states_json(render, tmp_path):
    out = _repo(render, tmp_path, lambda o: _round_without_states(
        o, reference=ROUND, adr=ADR, review=REVIEW, status="accepted"))
    moved = REVIEW.replace("review.md", "review-2.md")
    _git(out, "mv", REVIEW, moved)
    _entry(out, reference=ROUND, adr=ADR, review=moved, status="accepted")
    _commit(out)
    _needs_states(_gate(out), "review path changed")


def test_a_new_seal_on_the_same_reference_requires_states_json(render, tmp_path):
    # the review names no seal: only the states.json message counts
    out = _repo(render, tmp_path, lambda o: _round_without_states(
        o, reference=ROUND, adr=ADR, review=REVIEW, status="accepted"))
    _write(out, f"{ROUND}/boards/S02-desktop-light.png", "png-bytes-3")
    assert _seal(out, "--seal", ROUND, "--dep", CONTRACT).returncode == 0
    _commit(out)
    _needs_states(_gate(out), "seal changed")


def test_a_changed_review_file_requires_states_json(render, tmp_path):
    out = _repo(render, tmp_path, lambda o: _round_without_states(
        o, reference=ROUND, adr=ADR, review=REVIEW, status="accepted"))
    _write(out, REVIEW, (out / REVIEW).read_text() + "\n## Round 1.1\n\nDecision: GO\n")
    _commit(out)
    _needs_states(_gate(out), "review file changed")


def test_a_new_entry_file_requires_states_json(render, tmp_path):
    out = _repo(render, tmp_path, lambda o: _sealed(o))
    _entry(out, reference=ROUND)
    _commit(out)
    _needs_states(_gate(out), "new registry entry")


def test_an_untouched_accepted_round_without_states_json_stays_a_note(render, tmp_path):
    out = _repo(render, tmp_path, lambda o: _round_without_states(
        o, reference=ROUND, adr=ADR, review=REVIEW, status="accepted"))
    _write(out, "server/api.py", "x = 1\n")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "has no states.json" in r.stdout and "not touched" in r.stdout, r.stdout


def test_without_a_fork_point_the_duty_is_a_note(render, tmp_path):
    out = _render(render, tmp_path)
    _round_without_states(out, reference=ROUND)
    _git(out, "init", "-q", "-b", "main")
    _commit(out, "base")  # on main itself: no push range
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "fork point" in r.stdout and ROUND in r.stdout, r.stdout


# --- stories: the declaration (B4 judges the registry side) ------------------------------

@pytest.mark.parametrize("stories,ok", [
    ("absent", True),
    ("n/a: Pilot ohne Registry", True),
    (["DOC-US-001"], False),
])
def test_without_the_registry_module_stories_are_na_or_absent(render, tmp_path, stories, ok):
    out = _repo(render, tmp_path)
    states = _states() if stories == "absent" else _states(stories=stories)
    _go(out, states)
    _commit(out)
    r = _gate(out)
    assert (r.returncode == 0) is ok, r.stdout
    if not ok:
        assert "no feature registry" in r.stdout, r.stdout


def test_with_the_registry_module_a_touched_round_names_its_stories(render, tmp_path):
    out = _repo(render, tmp_path, feature_registry=True)
    _go(out, _states())
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "'stories' is required" in r.stdout, r.stdout
    _go(out, _states(stories="n/a: reine Shell, keine Story"))
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout


# --- the touched-round principle ----------------------------------------------------------

def test_an_untouched_round_gives_notes_where_a_touched_one_is_red(render, tmp_path):
    out = _repo(render, tmp_path, lambda o: _go(o, _states(stories=["DOC-US-001"]), state_catalogue=["default"]))
    # a new catalogue state and a story list without a registry: notes while untouched
    entry = json.loads((out / f"{REG}/web.json").read_text())
    entry["state_catalogue"] = ["default", "loading"]
    _write(out, f"{REG}/web.json", json.dumps(entry))
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "has no state 'loading'" in r.stdout and "no feature registry" in r.stdout, r.stdout
    # the push touches the round (a new review section): the same findings are red
    _write(out, REVIEW, (out / REVIEW).read_text() + "\n## Nachtrag\n")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1, r.stdout
    hard = "\n".join(_hard(r))
    assert "has no state 'loading'" in hard and "no feature registry" in hard, r.stdout


def _shared(out: Path, other_round: str) -> None:
    """`web` on ROUND and `ios` on `other_round`, one review file naming both seals."""
    seals = [_sealed(out, _states())]
    if other_round != ROUND:
        seals.append(_sealed(out, _states(), round_rel=other_round))
    _write(out, ADR, "# ADR-0009\n\n## Status\nAccepted\n")
    _write(out, REVIEW, "# Review\n\n" + "".join(f"manifest.sha256: {s}\n" for s in seals) + "\nDecision: GO\n")
    web = _entry(out, status="accepted", adr=ADR, review=REVIEW, reference=ROUND)
    _write(out, f"{REG}/ios.json", json.dumps({**web, "surface": "ios", "reference": other_round}))


def test_a_review_file_shared_by_two_rounds_is_red_when_touched(render, tmp_path):
    other = "docs/design/concepts/ios-round-1"
    out = _repo(render, tmp_path, lambda o: _shared(o, other))
    _write(out, "server/api.py", "x = 1\n")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0 and "share the review" in r.stdout, r.stdout
    _write(out, REVIEW, (out / REVIEW).read_text() + "\n## ios\n")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "share the review" in "\n".join(_hard(r)), r.stdout


def test_two_reference_folders_with_one_name_are_red_when_touched(render, tmp_path):
    # v2.93 B3: anchors and bound decisions name a round by its folder name
    other = f"docs/design/archive/{Path(ROUND).name}"
    out = _repo(render, tmp_path, lambda o: _shared(o, other))
    _write(out, "server/api.py", "x = 1\n")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0 and "share the folder name" in r.stdout, r.stdout
    _write(out, REVIEW, (out / REVIEW).read_text() + "\n## ios\n")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "share the folder name" in "\n".join(_hard(r)), r.stdout


def test_a_new_section_in_a_shared_review_of_one_round_touches_it(render, tmp_path):
    def base(out):
        _round_without_states(out, reference=ROUND, adr=ADR, review=REVIEW, status="accepted")
        web = json.loads((out / f"{REG}/web.json").read_text())
        _write(out, f"{REG}/ios.json", json.dumps({**web, "surface": "ios"}))
    out = _repo(render, tmp_path, base)
    _write(out, REVIEW, (out / REVIEW).read_text() + "\n## ios\n\nDecision: GO\n")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1, r.stdout
    assert "share the review" not in r.stdout, r.stdout
    hard = _hard(r)
    assert hard and all("has no states.json" in h and "review file changed" in h for h in hard), r.stdout


# --- v2.93 B4: the coverage is computed; a GO only with full coverage -------------------
# Red fixtures touch the round (the GO lands on `feature`), like the B1 tests — except the
# lost-coverage ones: that rule is a delta, hard for an untouched round too.

FREG = "docs/process/feature-registry"
ANCHOR = "web-round-1/shell-open#default"
DECISIONS = f"{ROUND}/entscheidungen.md"
LOCAL_REG = "docs/process/feature-registry.local.json"


def _ac(n: int, design: str | None = ANCHOR, **over) -> dict:
    return {"id": f"AC{n}", "text": f"Verhalten {n}.", **({"design": design} if design else {}), **over}


def _story(out: Path, *items: dict, sid: str = "STORY-0001", **over) -> None:
    data = {"id": sid, "title": "Shell", "story": "Als Nutzer sehe ich die Shell.",
            "acceptance": list(items), "tests": ["tests/test_shell.py"], **over}
    _write(out, f"{FREG}/{sid}.json", json.dumps(data))


def _cov(render, tmp_path, *items: dict, before=None, base=None, stories=("STORY-0001",), **states):
    """Both modules; `feature` adds STORY-0001 with `items` and a GO on the round, whose
    states.json lists `stories`; `before(out)` runs ahead of the seal."""
    out = _repo(render, tmp_path, base, feature_registry=True)
    _story(out, *items)
    if before:
        before(out)
    _go(out, _states(stories=list(stories), **states))
    _commit(out)
    return out


def _decide(out: Path, rel: str, *lines: str) -> None:
    have = (out / rel).read_text(encoding="utf-8") if (out / rel).exists() else "# Entscheidungen\n"
    _write(out, rel, have + "\n" + "".join(f"{ln}\n" for ln in lines))


def _uncovered(r, *acs: str) -> None:
    hard = [h for h in _hard(r) if "uncovered" in h]
    assert r.returncode == 1 and len(hard) == 1, r.stdout
    assert all(ac in hard[0] for ac in acs), r.stdout


DROP2 = "DECISION 2026-11-09 owner D-7: drop STORY-0001#AC2 — entfällt im Pilot"


def test_a_go_with_full_coverage_is_green(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2))
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "uncovered" not in r.stdout and "visible" not in r.stdout, r.stdout


def test_a_visible_item_without_coverage_is_red_naming_every_one(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), _ac(3, None))
    _uncovered(_gate(out), "STORY-0001#AC2", "STORY-0001#AC3")


def test_an_item_owned_by_a_shared_layer_does_not_count(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None, owned_by="backend"))
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def _two_surfaces(out: Path) -> None:
    _write(out, LOCAL_REG, json.dumps({"story_surfaces": "optional", "surfaces": ["web", "ios"]}))


def test_an_item_on_another_surface_does_not_count(render, tmp_path):
    def items(out):
        _two_surfaces(out)
        _story(out, _ac(1, surfaces=["ios"]), _ac(2, None, surfaces=["web"]), surfaces=["web", "ios"])
    out = _cov(render, tmp_path, before=items, surfaces=["ios"])
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    _go(out, _states(stories=["STORY-0001"], surfaces=["web", "ios"]))
    _commit(out)
    _uncovered(_gate(out), "STORY-0001#AC2")


def test_round_surfaces_outside_the_registry_surfaces_are_red(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), before=_two_surfaces, surfaces=["web", "tv"])
    r = _gate(out)
    assert r.returncode == 1 and "'surfaces' names 'tv', which the feature registry does not declare" \
        in "\n".join(_hard(r)), r.stdout


def test_an_unknown_story_in_stories_is_red(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), stories=("STORY-0001", "STORY-0009"))
    r = _gate(out)
    assert r.returncode == 1 and "'stories' names STORY-0009, which the feature registry does not hold" \
        in "\n".join(_hard(r)), r.stdout


def test_a_story_without_a_visible_item_is_a_note(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), stories=("STORY-0001", "STORY-0002"),
               before=lambda o: _story(o, _ac(1, None, owned_by="backend"), sid="STORY-0002"))
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "story STORY-0002 has no acceptance item visible to the round" in r.stdout, r.stdout


def test_a_duty_round_needs_one_visible_item(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1, None, owned_by="backend"))
    r = _gate(out)
    assert r.returncode == 1 and "no story in 'stories' has an acceptance item visible to the round" \
        in "\n".join(_hard(r)), r.stdout


# owner decisions with an ID

def test_a_decision_in_the_round_folder_covers(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), before=lambda o: _decide(o, DECISIONS, DROP2))
    r = _gate(out)
    assert r.returncode == 0, r.stdout


@pytest.mark.parametrize("reason", ["<Grund>", "<reason>", "TODO", "todo", "…", "..."])
def test_a_placeholder_reason_covers_nothing(render, tmp_path, reason):
    line = f"DECISION 2026-11-09 owner D-7: drop STORY-0001#AC2 — {reason}"
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), before=lambda o: _decide(o, DECISIONS, line))
    _uncovered(_gate(out), "AC2")


def test_a_decision_in_an_html_comment_covers_nothing(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None),
               before=lambda o: _decide(o, DECISIONS, "<!--", DROP2, "-->"))
    _uncovered(_gate(out), "AC2")


def test_a_decision_in_the_review_covers(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None))
    _decide(out, REVIEW, DROP2)
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def _contract_decision(*lines: str):
    return lambda out: _write(out, CONTRACT, CONTRACT_TEXT + "\n## 9. Decisions\n\n"
                              + "".join(f"{ln}\n" for ln in lines))


@pytest.mark.parametrize("token", ["web-round-1/D-7", "docs/web-round-1/D-7"])
def test_in_the_contract_only_a_decision_bound_to_the_round_covers(render, tmp_path, token):
    line = DROP2.replace("owner D-7", f"owner {token}")
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), before=_contract_decision(line))
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "names no round" not in r.stdout, r.stdout


def test_an_unbound_contract_decision_covers_nothing_and_asks_to_bind_it(render, tmp_path):
    question = "DECISION 2026-11-09 owner D-8: die Shell bleibt blau — Markenfarbe"
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), before=_contract_decision(DROP2, question))
    r = _gate(out)
    _uncovered(r, "STORY-0001#AC2")
    assert "owner decision D-7 changes acceptance items but names no round" in r.stdout, r.stdout
    assert "D-8" not in r.stdout, r.stdout


def test_a_contract_decision_needs_a_new_pin(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2))
    _contract_decision(DROP2.replace("owner D-7", "owner web-round-1/D-7"))(out)
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "changed without a re-pin" in r.stdout, r.stdout


def test_a_decision_bound_to_another_round_does_not_cover(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None))
    _decide(out, REVIEW, DROP2.replace("owner D-7", "owner web-round-0/D-7"))
    _commit(out)
    _uncovered(_gate(out), "STORY-0001#AC2")


@pytest.mark.parametrize("line", [
    "DECISION 2026-11-09 owner: drop STORY-0001#AC2 — ohne ID",
    "DECISION 2026-11-09 agent D-7: drop STORY-0001#AC2 — nicht vom Owner",
    f"```\n{DROP2}\n```",
    "DECISION 2026-11-09 owner D-7: drop STORY-0001#AC2",
])
def test_a_decision_without_id_owner_reason_or_outside_a_fence_does_not_cover(render, tmp_path, line):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), before=lambda o: _decide(o, DECISIONS, line))
    _uncovered(_gate(out), "STORY-0001#AC2")


def test_zero_padding_is_one_decision_id(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), before=lambda o: _decide(
        o, DECISIONS, DROP2.replace("D-7", "D7"),
        "DECISION 2026-11-09 owner D07: change STORY-0001#AC2 — anders formuliert"))
    r = _gate(out)
    assert r.returncode == 1 and "owner decision D7 stands 2 times with different text" \
        in "\n".join(_hard(r)), r.stdout


def test_a_dash_makes_another_decision_id(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), before=lambda o: _decide(
        o, DECISIONS, DROP2, "DECISION 2026-11-09 owner D7: change STORY-0001#AC2 — anders formuliert"))
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_a_repeated_decision_id_is_a_quote_only_word_for_word(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), before=lambda o: _decide(o, DECISIONS, DROP2))
    _decide(out, REVIEW, "- **" + DROP2.replace("  ", " ") + "**")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    _decide(out, REVIEW, DROP2.replace("entfällt im Pilot", "kommt später"))
    _commit(out)
    r = _gate(out)
    assert r.returncode == 1 and "owner decision D-7 stands" in "\n".join(_hard(r)), r.stdout


def test_a_decision_on_an_item_that_never_existed_is_red(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), before=lambda o: _decide(
        o, DECISIONS, "DECISION 2026-11-09 owner D-9: drop STORY-0001#AC9 — Tippfehler"))
    r = _gate(out)
    assert r.returncode == 1 and "names STORY-0001#AC9, never an item of STORY-0001" \
        in "\n".join(_hard(r)), r.stdout


def test_a_decision_on_a_retired_id_or_a_deleted_story_is_a_note(render, tmp_path):
    def before(out):
        _story(out, _ac(1), retired=[{"id": "AC3"}])
        _decide(out, DECISIONS, "DECISION 2026-11-09 owner D-3: drop STORY-0001#AC3 — gestrichen",
                "DECISION 2026-11-09 owner D-4: drop STORY-0005#AC1 — Story gelöscht")
    out = _cov(render, tmp_path, before=before)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "STORY-0001#AC3, a retired id" in r.stdout and "STORY-0005#AC1, a story the registry" \
        in r.stdout, r.stdout


def test_a_contract_decision_of_an_older_round_neither_covers_nor_collides(render, tmp_path):
    def before(out):
        _contract_decision("DECISION 2026-11-09 owner web-round-0/F1: drop STORY-0001#AC2 — alt")(out)
        _decide(out, DECISIONS, "DECISION 2026-11-09 owner F1: die Shell bleibt blau — Marke")
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), before=before)
    r = _gate(out)
    _uncovered(r, "STORY-0001#AC2")
    assert "stands" not in r.stdout, r.stdout


# the touched-round principle with the registry (B1 Grundsatz)

def _covered_base(*stories: str):
    """main: STORY-0001 (AC1, AC2 anchored) and the stories named, a GO on the round."""
    def base(out):
        _story(out, _ac(1), _ac(2))
        for sid in stories:
            _story(out, _ac(1), sid=sid)
        _go(out, _states(stories=["STORY-0001", *stories]))
    return base


def _touch(out: Path) -> None:
    _write(out, REVIEW, (out / REVIEW).read_text() + "\n## Nachtrag\n")
    _commit(out)


def test_a_deleted_story_is_a_note_while_untouched_and_red_once_touched(render, tmp_path):
    out = _repo(render, tmp_path, _covered_base("STORY-0002"), feature_registry=True)
    (out / FREG / "STORY-0002.json").unlink()
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "'stories' names STORY-0002, which the feature registry does not hold" in r.stdout, r.stdout
    assert "lost" not in r.stdout, r.stdout
    _touch(out)
    r = _gate(out)
    assert r.returncode == 1 and "names STORY-0002" in "\n".join(_hard(r)), r.stdout


def test_a_new_item_in_a_covered_story_is_a_note_while_untouched(render, tmp_path):
    out = _repo(render, tmp_path, _covered_base(), feature_registry=True)
    _story(out, _ac(1), _ac(2), _ac(3, None))
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0 and "STORY-0001#AC3" in r.stdout, r.stdout
    _touch(out)
    _uncovered(_gate(out), "STORY-0001#AC3")


def test_the_push_after_a_deletion_leaves_the_untouched_round_a_note(render, tmp_path):
    def base(out):
        _covered_base("STORY-0002")(out)
        (out / FREG / "STORY-0002.json").unlink()  # deleted on main already
        _decide(out, DECISIONS, "DECISION 2026-11-09 owner D-2: drop STORY-0002#AC1 — Story weg")
        _go(out, _states(stories=["STORY-0001", "STORY-0002"]))
    out = _repo(render, tmp_path, base, feature_registry=True)
    _write(out, "server/api.py", "x = 1\n")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "names STORY-0002" in r.stdout and "STORY-0002#AC1, a story the registry" in r.stdout, r.stdout


def test_a_decision_on_an_item_removed_without_retired_suggests_retired(render, tmp_path):
    def base(out):
        _story(out, _ac(1), _ac(3, None))
        _decide(out, DECISIONS, "DECISION 2026-11-09 owner D-3: drop STORY-0001#AC3 — gestrichen")
        _go(out, _states(stories=["STORY-0001"]))
    out = _repo(render, tmp_path, base, feature_registry=True)
    _story(out, _ac(1))
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "STORY-0001#AC3, which the fork point holds but this tree does not" in r.stdout \
        and "'retired'" in r.stdout, r.stdout


# lost coverage: a delta rule, hard for an untouched round too

def _lost(r, ac: str) -> None:
    hard = _hard(r)
    assert r.returncode == 1 and len(hard) == 1, r.stdout
    assert ac in hard[0] and "lost its coverage" in hard[0], r.stdout


def test_a_retired_anchored_item_is_green(render, tmp_path):
    out = _repo(render, tmp_path, _covered_base(), feature_registry=True)
    _story(out, _ac(1), retired=[{"id": "AC2"}])
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_an_anchor_gone_from_a_standing_item_is_red(render, tmp_path):
    out = _repo(render, tmp_path, _covered_base(), feature_registry=True)
    _story(out, _ac(1), _ac(2, None))
    _commit(out)
    _lost(_gate(out), "STORY-0001#AC2")


def _decided_base(contract_line: str):
    def base(out):
        _story(out, _ac(1), _ac(2, None))
        _contract_decision(contract_line)(out)
        _go(out, _states(stories=["STORY-0001"]))
    return base


BOUND2 = DROP2.replace("owner D-7", "owner web-round-1/D-7")


def test_a_dropped_bound_contract_decision_is_red(render, tmp_path):
    out = _repo(render, tmp_path, _decided_base(BOUND2), feature_registry=True)
    _write(out, CONTRACT, CONTRACT_TEXT)
    _entry(out, **{k: v for k, v in json.loads((out / f"{REG}/web.json").read_text()).items()
                   if k != "pin"})  # re-pinned: the pin is no trigger
    _commit(out)
    _lost(_gate(out), "STORY-0001#AC2")


def test_a_changed_contract_path_that_loses_the_decision_is_red(render, tmp_path):
    out = _repo(render, tmp_path, _decided_base(BOUND2), feature_registry=True)
    other = "docs/design/web-contract-2.md"
    _write(out, other, CONTRACT_TEXT)
    entry = json.loads((out / f"{REG}/web.json").read_text())
    entry.update(contract=other, pin=f"sha256:{_sha(out / other)}")
    _write(out, f"{REG}/web.json", json.dumps(entry))
    _commit(out)
    _lost(_gate(out), "STORY-0001#AC2")


def test_a_reference_moved_out_of_a_shared_round_is_red(render, tmp_path):
    ios_contract = "docs/design/ios-contract.md"
    other = "docs/design/concepts/ios-round-1"

    def base(out):
        _story(out, _ac(1), _ac(2, None))
        _go(out, _states(stories=["STORY-0001"]))
        _write(out, ios_contract, CONTRACT_TEXT + f"\n## 9. Decisions\n\n{BOUND2}\n")
        _write(out, f"{REG}/ios.json", json.dumps({
            "surface": "ios", "contract": ios_contract, "status": "draft",
            "pin": f"sha256:{_sha(out / ios_contract)}", "id_prefixes": ["S"], "reference": ROUND}))
    out = _repo(render, tmp_path, base, feature_registry=True)
    r = _gate(out)
    assert r.returncode == 0, r.stdout  # the ios contract's bound decision covers AC2
    _sealed(out, _states(stories="n/a: nur die iOS-Shell"), round_rel=other)
    ios = json.loads((out / f"{REG}/ios.json").read_text())
    _write(out, f"{REG}/ios.json", json.dumps({**ios, "reference": other}))
    _commit(out)
    _lost(_gate(out), "STORY-0001#AC2")


def _uncovered_base(contract: str = CONTRACT):
    """main: a GO on the round with STORY-0001#AC2 uncovered there already."""
    def base(out):
        _story(out, _ac(1), _ac(2, None))
        _go(out, _states(stories=["STORY-0001"]), contract=contract)
    return base


def test_an_item_uncovered_at_the_base_too_is_a_note_while_untouched(render, tmp_path):
    """Wächter: no coverage lost, the round untouched — the GO's gap is a note."""
    out = _repo(render, tmp_path, _uncovered_base(), feature_registry=True)
    _write(out, "server/api.py", "x = 1\n")
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0 and "STORY-0001#AC2" in r.stdout and "lost" not in r.stdout, r.stdout


def test_a_base_contract_that_cannot_be_read_counts_as_changed(render, tmp_path):
    out = _repo(render, tmp_path, _uncovered_base("docs/design/never-committed.md"),
                feature_registry=True)
    _entry(out, **{k: v for k, v in json.loads((out / f"{REG}/web.json").read_text()).items()
                   if k not in ("pin", "contract")})
    _commit(out)
    r = _gate(out)
    _lost(r, "STORY-0001#AC2")
    assert "cannot be read at the fork point" in r.stdout, r.stdout


def test_without_a_base_registry_lost_anchors_are_not_compared(render, tmp_path):
    def base(out):
        _covered_base()(out)
        _write(out, LOCAL_REG, json.dumps({"layout": "bogus"}))
    out = _repo(render, tmp_path, base, feature_registry=True)
    (out / LOCAL_REG).unlink()
    _story(out, _ac(1), _ac(2, None))
    _commit(out)
    r = _gate(out)
    assert r.returncode == 0, r.stdout
    assert "no base registry" in r.stdout and "lost design anchors are not compared" in r.stdout, r.stdout


# the table: --coverage and the review bundle

def test_coverage_prints_the_table_and_the_bundle_shows_it(render, tmp_path):
    out = _cov(render, tmp_path, _ac(1), _ac(2, None), _ac(3, None),
               before=lambda o: _decide(o, DECISIONS, DROP2.replace("AC2", "AC3")))
    r = subprocess.run([sys.executable, str(out / "scripts/process/check_design_contracts.py"),
                        str(out), "--coverage", "web"], capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    lines = r.stdout.splitlines()
    assert "| AC | covered by | viewports | themes | variants |" in lines, r.stdout
    assert "| STORY-0001#AC1 | web-round-1/shell-open#default | phone, standard | light, dark | ax3 |" \
        in lines, r.stdout
    assert "| STORY-0001#AC2 | **uncovered** | — | — | — |" in lines, r.stdout
    assert "| STORY-0001#AC3 | decision D-7 (drop) | — | — | — |" in lines, r.stdout
    r = subprocess.run([sys.executable, str(out / "scripts/process/check_design_contracts.py"),
                        str(out), "--coverage", "tv"], capture_output=True, text=True)
    assert r.returncode == 1 and "no design-contract entry for surface 'tv'" in r.stdout, r.stdout
    r = subprocess.run([sys.executable, str(out / "scripts/process/make_review_bundle.py"),
                        "--base", "main", "--skip-preflight"], cwd=out, capture_output=True, text=True)
    assert r.returncode == 0, r.stderr
    assert "  | STORY-0001#AC2 | **uncovered** | — | — | — |" in r.stdout, r.stdout

def test_the_docs_state_the_coverage(render, tmp_path):
    out = _render(render, tmp_path)
    doc = (out / "docs/process/modules/design-contracts.md").read_text(encoding="utf-8")
    assert "--coverage <surface>" in doc and "lost its coverage" in doc and "owner <round>/<ID>" in doc
    # v2.133 U5: repository files own values and rules; an export never redefines the target
    flat = " ".join(doc.split())
    assert "A lower norm never silently overrides a higher one" in flat
    assert ("A lower norm never silently overrides a higher one: correct it in the same piece of work. "
            "Repository values govern; exports illustrate approved targets.") in flat
    review = (out / f"{REG}/templates/independent-review.md").read_text(encoding="utf-8")
    assert "--coverage <surface>" in review


# --- v2.102 (#443): headings read through markdown_read, ambiguity asks -------------------

@pytest.mark.parametrize("tail,needle", [
    ("```md\n```suffix\n### C01 Composer again\n```\n", "reads as text, but as quoted"),
    ("<!--\n```\n-->\n\n### C01 Composer again\n", "a code fence stands inside the HTML comment"),
    ("### C09 Spare ### C01 Composer again\n", "U+2028"),
])
def test_a_contract_that_reads_two_ways_is_hard(render, tmp_path, tail, needle):
    """#443 AC-3..AC-5: a clause the gate could read as defined, the render not — or the
    other way round — is asked, not guessed."""
    out = _render(render, tmp_path)
    c = _write(out, CONTRACT, CONTRACT_TEXT + "\n" + tail)
    _entry(out, pin=f"sha256:{_sha(c)}")
    r = _gate(out)
    hard = "\n".join(_hard(r))
    assert r.returncode == 1 and f"contract {CONTRACT}: line" in hard and needle in hard, r.stdout


@pytest.mark.parametrize("tail,twice", [
    ("##\nC01 Composer again\n", False),  # `##` alone is an empty heading (#443 AC-2)
    ("<!--\n### C01 Composer draft\n-->\n", False),  # a commented heading defines nothing
    ("   ### C01 Composer again\n", True),  # up to three spaces in is still a heading
])
def test_a_duplicate_clause_is_one_a_reader_sees(render, tmp_path, tail, twice):
    out = _render(render, tmp_path)
    c = _write(out, CONTRACT, CONTRACT_TEXT + "\n" + tail)
    _entry(out, pin=f"sha256:{_sha(c)}")
    r = _gate(out)
    assert ("ID C01 is defined by 2 headings" in r.stdout) is twice, r.stdout
    assert (r.returncode == 1) is twice, r.stdout


@pytest.mark.parametrize("body", [
    "design-contract: web\n\n## Design Contract Trace\n\n# Next\n",  # the trace ends at `#` too
    "design-contract: web\n\n## Design Contract Trace\n\n##\nC01\n",  # `##` ends it, joins nothing
])
def test_the_trace_is_what_a_reader_sees(render, tmp_path, body):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _plan(out, body)
    r = _gate(out)
    assert r.returncode == 1 and "`## Design Contract Trace` is missing or empty" in r.stdout, r.stdout


def test_an_indented_trace_heading_counts(render, tmp_path):
    out = _declared_repo(render, tmp_path, {"from": "2026-10-01"})
    _plan(out, "design-contract: web\n\n   ## Design Contract Trace ##\n\nC01.\n")
    r = _gate(out)
    assert r.returncode == 0, r.stdout


def test_an_inline_comment_over_a_blank_line_hides_no_surface_section(render, tmp_path):
    """v2.102 named change: the trace's scope reads `markdown_read`, not `check_ui._readable` —
    an inline `<!--` closes within its paragraph or is text, as rendered."""
    out = _repo(render, tmp_path)
    _ios_contract(out)
    _plan(out, "design-contract: web\n\n## Design Contract Trace\n\nnote <!-- draft\n\n"
               "### Surface: ios\n\nC01.\n\n-->\n")
    r = _gate(out)
    assert r.returncode == 1 and "names unbound surface `ios`" in "\n".join(_hard(r)), r.stdout


@pytest.mark.parametrize("tail,needle", [
    ("```md\n```suffix\n## Design Contract Trace\n```\n", "reads as text, but as quoted"),
    ("<!--\n```\n-->\n\n## Implementation\n", "a code fence stands inside the HTML comment"),
    ("## Design Contract Trace C01\n", "U+2028"),
])
def test_a_plan_whose_trace_reads_two_ways_is_hard(render, tmp_path, tail, needle):
    out = _repo(render, tmp_path)
    _plan(out, "design-contract: web\n\n## Design Contract Trace\n\nC01.\n\n" + tail)
    r = _gate(out)
    hard = "\n".join(_hard(r))
    assert r.returncode == 1 and f"{PLAN}: line" in hard and needle in hard, r.stdout


def test_iterating_status_allows_redesign_without_seal(render, tmp_path):
    """P9.3 (AC-11): status='iterating' emits a single note and skips ADR, GO review,
    reference seal verification and touched-round checks, while still checking the contract
    file and its sha256 pin."""
    out = _render(render, tmp_path)
    _write(out, f"{ROUND}/board.png", "not-sealed-yet\n")
    _entry(out, status="iterating", reference=ROUND)
    r = _gate(out)
    assert r.returncode == 0, r.stdout + r.stderr
    assert _hard(r) == [], r.stdout
    notes = [ln for ln in r.stdout.splitlines() if "is iterating" in ln]
    assert len(notes) == 1, r.stdout
    assert "manifest.sha256" not in r.stdout and "requires 'adr'" not in r.stdout, r.stdout

    # Contract integrity (sha256 pin) is still enforced while iterating
    _write(out, CONTRACT, CONTRACT_TEXT + "\n### C03 New widget\n")
    r2 = _gate(out)
    assert r2.returncode == 1 and "changed without a re-pin" in r2.stdout, r2.stdout

