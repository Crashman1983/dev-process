"""Core process doc, command-router, policy-budget, and template-spine invariants."""
import json
import re
import subprocess
import sys
from pathlib import Path

REPO = Path(__file__).resolve().parent.parent

CORE = [
    "start-here.md",
    "mandatory-rules.md",
    "risk-tiers.md",
    "workflow.md",
    "commits.md",
    "code-craft.md",
    "testing.md",
    "releases.md",
    "verification-independence.md",
    "refute.md",
    "failure-catalog.md",
    "review-checklist.md",
    "definition-of-ready-and-done.md",
    "journal-state-plans.md",
    "design-template.md",
    "adr/README.md",
    "adr/template.md",
    "optimization.md",
]
KENNI = ["KenniNext", "Kenni", "user_id=1", "Seb", "Signal", "SvelteKit"]


def _read(out: Path, rel: str) -> str:
    return (out / rel).read_text(encoding="utf-8")


def test_core_docs_present_clean_and_no_leaks(render_ro):
    out = render_ro({"project_name": "demo"})
    for rel in CORE:
        p = out / "docs/process" / rel
        assert p.is_file(), rel
        text = p.read_text(encoding="utf-8")
        assert not re.search(r"{{|{%|{#", text), f"jinja leak in {rel}"
        for k in KENNI:
            assert k not in text, f"reference-project term '{k}' leaked in {rel}"


def test_product_contract_in_core_process_docs(render_ro):
    out = render_ro({"project_name": "demo"})
    workflow = _read(out, "docs/process/workflow.md")
    for token in ("## Reality check", "build|no-build|reuse|recut|consolidate",
                  "## Owner examples", "EX-<n>", "ac-provenance.json", "ex-unproven"):
        assert token in workflow, token
    tower = _read(out, "docs/process/tower.md")
    for token in ("--section owner_examples", "confirm <work> --examples", "--digest", "--risk"):
        assert token in tower, token
    optimization = _read(out, "docs/process/optimization.md")
    for token in ("Effectiveness", "Correctness", "Efficiency", "process_kpis.py product"):
        assert token in optimization, token


def test_kernel_and_dynamic_module_lists(render_ro):
    out = render_ro({
        "project_name": "demo",
        "harnesses": {"claude": True, "copilot": True, "agents_md": True},
        "modules": {"sbom": True, "telemetry": True},
    })
    kernel_doc = _read(out, "docs/process/kernel.md")
    assert "<!-- KERNEL:START -->" in kernel_doc and "<!-- KERNEL:END -->" in kernel_doc
    kernel_block = kernel_doc.split("<!-- KERNEL:START -->")[1].split("<!-- KERNEL:END -->")[0]
    for anchor in ("CLAUDE.md", "AGENTS.md", ".github/copilot-instructions.md"):
        text = _read(out, anchor)
        assert kernel_block in text, anchor
        assert "docs/process/modules/sbom.md" in text, anchor
        assert "docs/process/modules/telemetry.md" in text, anchor
        assert "docs/process/modules/speckit.md" not in text, anchor


def test_tier_banding_and_tier2_light_canon(render_ro):
    out = render_ro({"project_name": "demo", "harnesses": {"claude": True}})
    rt = _read(out, "docs/process/risk-tiers.md")
    assert "Tier 4" not in rt
    for phrase in ("Recognizing your tier", "persistence", "untrusted",
                   "skipped plan-review work=<id>-plan: tier-2-light"):
        assert phrase in rt, phrase
    assert "skipped plan-review work=<id>:" not in rt
    # Intact-guard exception stays single-owned in risk-tiers.md
    assert "intact" in rt.lower() and "hardening" in rt.lower()
    # Canonical Tier-2-Light skip notation synced to tower.md and /plan
    canon = "skipped plan-review work=<id>-plan: tier-2-light"
    assert canon in _read(out, "docs/process/tower.md")
    assert canon in _read(out, ".claude/commands/plan.md")


def test_canonical_process_docs_own_their_contracts(render_ro):
    """Single-owner contract checks across core docs (without pinning duplicated prose)."""
    out = render_ro({"project_name": "demo", "harnesses": {"claude": True}})

    start = _read(out, "docs/process/start-here.md")
    assert "## Anchors" in start and "definition-of-ready-and-done.md" in start

    rules = _read(out, "docs/process/mandatory-rules.md")
    assert "REVIEW" in rules and "attestation" in rules and "REPLAN" in rules
    assert "definition-of-ready-and-done.md" in rules

    wf = _read(out, "docs/process/workflow.md")
    for token in ("Plan", "Execute", "Review", "ROOT-CAUSE", "REPLAN", "Spike", "definition-of-ready-and-done.md"):
        assert token in wf, token

    vi = " ".join(_read(out, "docs/process/verification-independence.md").split())
    for token in ("## Enforcement", "check_review.py", "REVIEW", "single-family",
                  "review-waived", "attested", "What blocks", "80", "closed list", "round-cap"):
        assert token in vi, token
    assert "directly named in a configured suite command, including an explicit test file" in vi

    chk = _read(out, "docs/process/review-checklist.md")
    for token in ("## Security", "redirect", "sink", "## Performance", "N+1",
                  "## Observability", "fail fast", "Plan decides:",
                  "The report frames the findings", "definition-of-ready-and-done.md"):
        assert token in chk, token
    assert "one owner" in chk.lower()

    jsp = _read(out, "docs/process/journal-state-plans.md")
    for token in ("ROOT-CAUSE", "REPLAN", "REVIEW-EXCEPTION", "## Parallel efforts",
                  "## Retention", "compact_journal.py", "tidy.py"):
        assert token in jsp, token

    refute = _read(out, "docs/process/refute.md")
    assert "REFUTE" in refute and "required_records.py" in refute

    train = _read(out, "docs/process/train.md")
    for token in ("PROCESS_SUITE_ABORT", "PROCESS_DISK_FLOOR_GB", "merge_route.py",
                  "PROCESS_TRAIN_PUSH_TIMEOUT_SECONDS", "offender", "new-test"):
        assert token in train, token

    testing = _read(out, "docs/process/testing.md")
    for token in ("Test lanes are a shared resource", "PYTEST_XDIST_WORKER",
                  "docs/process/ui-hygiene.local.json", "gate_modes.py restore ui-check",
                  "quiet.py", "PROCESS_SUITE_ABORT", "select_shadow", "shadow-report", "decides nothing",
                  "its own commit", "export-ignore"):
        assert token in testing, token

    # v2.117 (#490, #493): the healing contract and "Temp space" have their owner here
    for token in ("## Temp space", "mktemp -d", "tidy.py --tmp", "### Healing a red run", "RETRY_MAX_IDS",
                  "test_workers", "process-flakes.jsonl", "retried", '"narrow": true', "PROCESS_HEAL_NARROW",
                  "PROCESS_HEAL_STAGE", "pytest_heal", "post-steps do not read what its",
                  "only steps that cannot fail the", "Never a step that can make the stage red"):
        assert token in testing, token
    for token in ('"unit"', "memory-host", "memory-exit"):
        assert token in train, token
    # v2.119 T (#501): a timeout under host load is the environment
    for token in ("timeout_signatures", "load-stop", "load_wait", "flakes.py timeouts"):
        assert token in train, token
    assert "timeout_signatures" in testing and "never regexes" in testing
    cert = _read(out, "scripts/process/certificate.py")
    assert "`retried`" in cert and "`lane_suffix`" in cert  # A4: the contract in the docstring

    tower = _read(out, "docs/process/tower.md")
    for token in ("leftover-tmp", "tmp-in-ram", "`flaky`", "`environment-load`"):
        assert token in tower, token
    for token in ("track_refs", "## Minimal LAN view (`tower_ui.py`)",
                  "dispatch.py queue move", "dispatch.py queue drop",
                  "TOWER_UI_TOKEN", "--read-only", "no TLS", "--harness codex",
                  "dispatch.py autopilot"):
        assert token in tower, token


def test_claude_commands_stay_thin_routers(render_ro):
    """Claude slash commands stay concise routers pointing to canonical docs/process/*.md owners."""
    out = render_ro({"project_name": "demo", "harnesses": {"claude": True}})
    expectations = {
        "plan.md": ("docs/process/workflow.md", "docs/process/risk-tiers.md", "plan-session model:", 120),
        "execute.md": ("docs/process/workflow.md", "ROOT-CAUSE", "REPLAN", 80),
        "review.md": ("docs/process/verification-independence.md", "attest.py", "make_review_bundle.py", 80),
        "tower.md": ("docs/process/tower.md", "docs/process/optimization.md", "dispatch.py autopilot --tidy", 120),
    }
    for name, (*tokens, max_lines) in expectations.items():
        text = _read(out, f".claude/commands/{name}")
        assert len(text.splitlines()) <= max_lines, f"{name} bloated to {len(text.splitlines())} lines"
        for tok in tokens:
            assert tok in text, f"{name} missing {tok!r}"
    steward = _read(out, ".claude/commands/tower.md").lower()
    assert "never implement" in steward and "never review" in steward and "never attest" in steward


def test_steward_starts_as_tower_in_claude_and_antigravity(render_ro):
    """#453: Claude Code ships a built-in /steward that shadows a project command of that
    name (\"A custom /steward isn't loaded … rename it\"), so the steward starts as /tower."""
    out = render_ro({"project_name": "demo", "harness": "claude+antigravity",
                     "harnesses": {"claude": True, "agents_md": True, "copilot": True}})
    assert not (out / ".claude/commands/steward.md").exists()
    assert not (out / ".agents/skills/steward").exists()
    claude = _read(out, ".claude/commands/tower.md")
    skill = _read(out, ".agents/skills/tower/SKILL.md")
    assert claude.startswith("# /tower") and "name: tower" in skill and "# /tower" in skill
    assert "/loop 30m /tower" in claude
    for text in (claude, skill):
        # #484: the steward.local.md fallback is gone in v2.118; the overlay is tower.local.md
        assert "docs/process/commands/tower.local.md" in text and "steward.local.md" not in text
    for path in sorted(out.rglob("*")):
        if path.is_file() and ".git" not in path.parts:
            raw = path.read_bytes()
            if b"\0" in raw:
                continue  # binary
            text = raw.decode("utf-8", errors="ignore")
            assert not re.search(r"(?:^|[\s`(\"'])/steward\b", text), path


def test_owner_questions_have_one_owner_and_keep_their_guardrails(render_ro):
    """#475: the steward relayed a worker's jargon to the owner. tower.md owns how a worker
    question is sorted and how the owner is asked; every steward surface points there and
    keeps the relay guardrails v2.113.1 restored."""
    out = render_ro({"project_name": "demo", "harness": "claude+antigravity",
                     "harnesses": {"claude": True, "agents_md": True, "copilot": True}})
    rule = " ".join(_read(out, "docs/process/tower.md").split())
    for token in ("DECISION <date> steward:", "at most two plain sentences", "how, not what",
                  "never writes an `owner` line", "attest.py --exception", "`--over-wip`",
                  "everyday language", '"we are here"', "consequence the owner would feel",
                  "no formula, internal ID or term left untranslated", "a visible draft",
                  "destructive", "taste (UI/UX)", "a goal or a priority beyond the existing rules",
                  "product or compatibility promises", "costs or risks the owner carries",
                  "(round cap, review waiver)", "widening the mandate, floors, budgets, a release",
                  "the owner may overrule", "the recommendation first"):
        assert token in rule, token
    assert "what only the owner can answer" not in rule
    surfaces = {".claude/commands/tower.md": ("(Recommended)", 'bare "worker blocked"', "batching up to 4",
                                                "never edit a live worker's plan silently", "`preview`"),
                ".agents/skills/tower/SKILL.md": ("(Recommended)", 'bare "worker blocked"', "batching up to 4",
                                                    "without silently editing a live worker's plan"),
                "AGENTS.md": (), ".github/copilot-instructions.md": ()}
    for rel, guards in surfaces.items():
        text = " ".join(_read(out, rel).split())
        assert "A worker's decision partner" in text and "DECISION <date> steward:" in text, rel
        assert "everyday language" in text and "never" in text and "`owner` line for" in text, rel
        for g in guards:
            assert g.lower() in text.lower(), (rel, g)
    # the second text that won over tower.md in #475 must not come back elsewhere
    for rel in ("scripts/process/dispatch.py", "scripts/process/tower.py",
                ".claude/commands/plan.md", ".claude/commands/execute.md"):
        text = _read(out, rel)
        assert "product principle" not in text and "owner decisions" not in text, rel
        assert "relays it to the owner" not in text and "owner questions" not in text, rel
    assert "A worker's decision partner" in _read(out, "scripts/process/dispatch.py")


def test_screens_line_is_qualified_and_execute_names_d8(render_ro):
    """v2.118 integration review: the steward runs `ui_evidence.py today` only where
    tower_ui.py runs (off by default), on each wake (`## Loop`), the same in the command
    and the skill; an execute worker learns D8 before the merge push, not from a note."""
    out = render_ro({"project_name": "demo", "harness": "claude+antigravity",
                     "harnesses": {"claude": True, "agents_md": True, "copilot": True}})
    import importlib
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        sys.modules.pop("check_overlays", None)
        co = importlib.import_module("check_overlays")
        claude = _read(out, ".claude/commands/tower.md")
        loop = co.sections(claude)["## Loop"]
        assert "ui_evidence.py today --mark --url" in loop
        assert "ui_evidence.py today" not in co.sections(claude)["## Improvement loop — the process gets measurably better"]
    finally:
        sys.path.remove(str(out / "scripts/process"))
        sys.modules.pop("check_overlays", None)
    qualifier = "Where tower_ui.py is running (`modules.tower_ui`):"
    for rel in (".claude/commands/tower.md", ".agents/skills/tower/SKILL.md"):
        text = " ".join(_read(out, rel).split())
        assert f"{qualifier} each round, run `uv run scripts/process/ui_evidence.py today --mark --url <tower URL>`" \
            in text, rel
    for rel in (".claude/commands/execute.md", ".agents/skills/execute/SKILL.md"):
        text = " ".join(_read(out, rel).split())
        assert "D8" in text and "before/after pair" in text and "`ui-check: n/a — <reason>`" in text, rel
        assert "merge push" in text, rel


def test_review_findings_v2118_docs(render_ro):
    """v2.118 integration review: overlays.md names the retired-name red; testing.md says
    `areas.ui` feeds ui-check and the D8 arm of review, and lists the exact system paths
    a lane command may name (lane.py SYSTEM_PREFIXES / SYSTEM_FILES)."""
    out = render_ro({"project_name": "demo", "harnesses": {"claude": True}})
    ov = " ".join(_read(out, "docs/process/overlays.md").split())
    assert "**retired overlay name** → red" in ov
    testing = " ".join(_read(out, "docs/process/testing.md").split())
    assert "the D8 arm of `review`" in testing and "hard on the merge push" in testing
    assert "One template gate reads an area" not in testing
    assert "`/usr /bin /sbin /lib /lib32 /lib64 /etc /proc /sys`" in testing
    assert "`/dev/stdin`, `/dev/stdout`, `/dev/stderr`" in testing
    assert "/lib*" not in testing and "/dev/std*" not in testing
    assert "In Arbeit" not in _read(out, "docs/process/tower.md")


def test_usability_verdict_docs_v2119(render_ro):
    """v2.119 U (#498): D9 and the stress-fixture clause of D8, the judging list of the
    checklist, the steward's own verdict and its `usability-limited` line, the Tier 0–1
    commit line, the review sentence and the `ui_fixture` contract stand in every surface."""
    out = render_ro({"project_name": "demo", "harness": "claude+antigravity",
                     "harnesses": {"claude": True, "agents_md": True, "copilot": True}})

    def flat(rel: str) -> str:
        return " ".join(_read(out, rel).split())
    dod = flat("docs/process/definition-of-ready-and-done.md")
    assert "| D9 | A UI story's screenshots are **judged for usability, not only described**" in dod
    assert "rendered from the declared stress fixture (`ui_fixture` in `testing.local.json`" in dod
    checklist = flat("docs/process/review-checklist.md")
    for key in ("purpose", "primary", "controls", "volume", "states", "tasks"):
        assert f"`UX {key}:`" in checklist, key
    assert "**Judge usability, do not only describe** (DoD D9)" in checklist
    assert "the whole screen before the delta" in checklist
    assert "for a new navigation surface, what it does that the existing one does not" in checklist
    assert "**focus, hover or error states**" in checklist
    for rel in (".claude/commands/tower.md", ".agents/skills/tower/SKILL.md"):
        text = flat(rel)
        assert "give your own `Usability:` verdict and a fix, or an A/B with your pick — never a bare option" \
            in text, rel
        assert "`DECISION <date> steward: usability-limited work=<id> after=<id7>,… — <reasons>`" in text, rel
        assert "before/after" in text and "before anything is built" in text, rel
    for rel in (".claude/commands/quick.md", ".agents/skills/quick/SKILL.md", "docs/process/workflow.md"):
        assert "`usability: usable — <reasons>` at or after" in flat(rel), rel
    for rel in (".claude/commands/review.md", ".agents/skills/review/SKILL.md"):
        assert "write the UX block the bundle's USABILITY section asks for — whole screen before delta" \
            in flat(rel), rel
    testing = flat("docs/process/testing.md")
    assert '`ui_fixture` — the stress data of UI screenshots' in testing
    assert '{"synthetic": true, "entries": <int>, "longest": <int>, "empty": <bool>}' in testing
    assert "never reads production or customer data" in testing
    assert "`ui-fixture.json` in evidence directories" in flat("docs/process/journal-state-plans.md")
    # v2.133 U1/U3/U4 (#372): intended hierarchy in the design, early look at a required render,
    # the six meanings name the visible consequence; six keys, whole AFTER first, vetoes stay
    design = flat("docs/process/design-template.md")
    assert ("For UI, state responsive reading order, grouping and emphasis; delegate with the approved "
            "reference or the task intent and constraints.") in design
    assert ("Inspect the most revealing required AFTER early; correct in scope and reuse it while it still "
            "shows the final state.") in dod
    assert "The implementer looks at" not in dod
    assert "`UX primary:` (visual hierarchy leads to the primary action)" in checklist
    assert "`UX controls:` (each control's effect is clear, with labels and grouping where needed)" in checklist
    assert ("`UX states:` (captured states are visibly distinct and unambiguous: empty, error, focus, hover, "
            "selection)") in checklist
    # D8 reaches every Quick adapter through the shared Workflow Quick paragraph
    quick = flat("docs/process/workflow.md").split("## Quick", 1)[1].split("## Spike", 1)[0]
    assert "(DoD D8–D9)" in quick
    assert "`docs/process/workflow.md` (Quick)" in flat(".github/prompts/quick.prompt.md")
    assert "**`limited` and `not usable` block:**" in checklist


def test_failure_catalog_pointers_pass_doc_drift(render_ro):
    out = render_ro({"project_name": "demo", "modules": {"doc_drift_gate": True}})
    r = subprocess.run([sys.executable, str(out / "scripts/process/check_doc_drift.py"), str(out)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr


def test_every_start_example_names_the_track(render_ro):
    """Every `dispatch.py start --issue` example in rendered docs shows `--track`."""
    out = render_ro({
        "project_name": "demo",
        "harnesses": {"claude": True, "copilot": True, "agents_md": True},
        "modules": {"speckit": True, "telemetry": True, "github_issues": True},
    })
    pat = re.compile(r"`[^`]*dispatch\.py\s+start\b[^`]*--issue\b[^`]*`")
    for p in sorted(out.rglob("*.md")):
        if ".process-work" in p.parts:
            continue
        text = p.read_text(encoding="utf-8", errors="ignore")
        for m in pat.finditer(text):
            assert "--track" in m.group(0), f"{p.relative_to(out)}: {m.group(0)}"


def test_model_policy_json_valid_and_within_byte_budgets(render_ro):
    out = render_ro({"project_name": "demo"})
    main_p = out / "docs/process/model-policy.json"
    codex_p = out / "docs/process/model-policy.codex.json"
    assert main_p.stat().st_size < 3400, main_p.stat().st_size
    assert codex_p.stat().st_size < 1600, codex_p.stat().st_size
    json.loads(main_p.read_text(encoding="utf-8"))
    json.loads(codex_p.read_text(encoding="utf-8"))


def test_dor_dod_doc_and_ears_catalog(render_ro):
    out = render_ro({"project_name": "d", "modules": {}})
    dod = out / "docs/process/definition-of-ready-and-done.md"
    assert dod.is_file()
    text = dod.read_text(encoding="utf-8")
    assert "Definition of Ready" in text and "Definition of Done" in text
    assert "always evaluated" in text and "documented, justified deviation" in text
    assert "Amending these checklists" in text
    assert "project-onboarding" in text.replace("project onboarding", "project-onboarding")
    for pat in ("Ubiquitous", "Event-driven", "State-driven",
                "Unwanted behaviour", "Optional feature"):
        assert pat in text, pat
    assert "While <state>" in text and "If <undesired condition>" in text
    ref = "definition-of-ready-and-done.md"
    for rel in ("workflow.md", "mandatory-rules.md", "review-checklist.md", "start-here.md"):
        assert ref in (out / "docs/process" / rel).read_text(encoding="utf-8"), rel
    assert "Definition of ready (project onboarding)" in _read(out, "docs/process/start-here.md")


def test_template_spine_answers_and_process_work(render_ro):
    out = render_ro({"project_name": "demo"})
    answers = _read(out, ".copier-answers.yml")
    assert "_src_path" in answers and "harnesses" in answers
    for excluded in ("copier.yml", "tests", "docs/design"):
        assert not (out / excluded).exists(), excluded
    for rel in (
        "docs/process/mandatory-rules.md",
        ".process-work/README.md",
        ".process-work/journal/.gitkeep",
        ".process-work/plans/.gitkeep",
        ".process-work/state/.gitkeep",
    ):
        assert (out / rel).is_file(), rel


def test_maintaining_doc_exists_and_is_german():
    text = (REPO / "MAINTAINING.md").read_text(encoding="utf-8")
    assert "Pflege von dev-process" in text and "generisch" in text


def test_tower_live_digest_is_acknowledged_after_sending(render_ro):
    out = render_ro({"project_name": "demo", "harness": "claude+antigravity",
                     "harnesses": {"claude": True, "agents_md": True, "copilot": True}})
    for rel in (".claude/commands/tower.md", ".agents/skills/tower/SKILL.md", "docs/process/tower.md"):
        text = " ".join(_read(out, rel).split())
        assert re.search(
            r"With (?:`ui_live_acceptance`|live acceptance) enabled on integration, run "
            r"`uv run scripts/process/ui_evidence\.py today \[--url <tower URL>\]`[^.]*\. "
            r"Omit `--url` when Tower UI is off\. (?:On success, send|Send successful,).*?"
            r"to the owner, then run `uv run scripts/process/ui_evidence\.py today --mark`", text,
        ), rel
        assert "ui_evidence.py today --mark --url <tower URL>" in text, rel


def test_review_docs_link_to_one_scale_and_use_residual_routing(render_ro):
    """AC-1/8–10: the downstream docs and harnesses share the scale and issue rule."""
    out = render_ro({"project_name": "demo", "harnesses": {"claude": True, "copilot": True, "antigravity": True},
                     "modules": {"github_issues": True}})
    section = "What blocks, and when the rounds stop"
    canon = _read(out, "docs/process/verification-independence.md").split(section, 1)[-1]
    for token in ("rules/review-judgment.md", "closed list", "round-cap", "phase=plan"):
        assert token in canon
    rule = _read(out, "docs/process/rules/review-judgment.md")
    for token in ("BLOCKER", "MAJOR", "MINOR", "NIT", "80", "closed list"):
        assert token in rule
    # the plan adapters and refute.md link the section; the review adapters build the bundle,
    # which carries the rule itself (structural rebuild T1)
    for rel in ("docs/process/refute.md", ".claude/commands/plan.md", ".agents/skills/plan/SKILL.md"):
        assert section in _read(out, rel), rel
    for rel in (".claude/commands/review.md", ".github/prompts/review.prompt.md"):
        assert "docs/process/rules/" in _read(out, rel), rel
    rule4 = next(line for line in _read(out, "docs/process/mandatory-rules.md").splitlines()
                 if line.startswith("4. "))
    assert "the owner decides once, at the code-review round cap" in rule4
    assert "a `rebuild` sends the plan through a new plan review" in rule4
    design = _read(out, "docs/process/design-template.md")
    assert re.search(r"## Residuals\b.*?- \*\*R1\*\* \[data\].*?`scripts/process/certificate.py`", design, re.S)
    refute = _read(out, "docs/process/refute.md").split("## What happens with the findings", 1)[1]
    for token in ("correctness or security defect", "explicit owner DECISION",
                  "historical AC or DoD miss on its own", "[production]", "[data]", "[security]",
                  "risks.md", "DoD-deviation:", "action=accept"):
        assert token in refute
    assert "What happens with the findings" in _read(out, "docs/process/modules/github-issues.md")


def test_steward_shares_train_risk_preview_before_deploy(render_ro):
    out = render_ro({"project_name": "demo", "harnesses": {"claude": True, "antigravity": True}})
    for path in (".claude/commands/tower.md", ".agents/skills/tower/SKILL.md"):
        step = next(line for line in _read(out, path).splitlines() if "Merge train:" in line)
        preview = step.index("train.py plan")
        relay = step.index("share", preview)
        deploy = step.index("train.py run --deploy", relay)
        handoff = step[relay:deploy]
        assert "owner" in handoff and "unknown" in handoff and "integration-base" in handoff
        assert "deploy-wide risk total" in handoff


def test_armed_selection_is_documented(render_ro):
    content = _read(render_ro({"project_name": "demo"}), "docs/process/testing.md")
    for needle in ("train_select", "test_select.py arm", "--without-evidence", "test_select.py disarm",
                   "test_select.py nightly", "selected tests only", "selection-suspect"):
        assert needle in content


def test_nightly_job_timeout_is_documented(render_ro):
    out = render_ro({"project_name": "demo"})
    testing = _read(out, "docs/process/testing.md").split("A project job works", 1)[1]
    job = testing.split("A possible selection miss", 1)[0]
    assert "`merge_suite_timeout`" in job
    assert "one hour" in job


def test_news_documents_nightly_coverage(render_ro):
    out = render_ro({"project_name": "demo"})
    news = _read(out, "docs/process/news.md")
    assert "Nightly coverage" in news
    assert "possible selection misses" in news


def test_status_docs_name_the_blocked_classes_and_answer_row(render_ro):
    out = render_ro({"project_name": "demo", "harnesses": {"claude": True, "antigravity": True}})
    tower = _read(out, "docs/process/tower.md")
    for token in ("Merged means done", "stale-blocked", "owner-answer.blocked", "unclassified"):
        assert token in tower
    for rel in ("docs/process/tower.md", "docs/process/train.md",
                ".claude/commands/execute.md", ".claude/commands/plan.md", ".claude/commands/report.md",
                ".agents/skills/execute/SKILL.md", ".agents/skills/report/SKILL.md",
                ".agents/skills/tower/SKILL.md"):
        text = _read(out, rel)
        assert "--class" in text
        for cls in ("decision", "form", "red", "wait", "infra", "other"):
            assert f"`{cls}`" in text, (rel, cls)


def test_capture_commands_documented(render_ro):
    root = render_ro({"project_name": "d"}, raw=True)
    docs = root / "docs/process"
    assert not (docs / "improvement-weekly.md").exists()
    optimization = (docs / "optimization.md").read_text(encoding="utf-8")
    for command in ("attest", "owner-touch", "cohort freeze", "cohort check", "outcomes",
                    "yield", "waste", "losses"):
        assert f"process_kpis.py {command}" in optimization
    assert "`would-write`" in optimization and "blocking owner wait" in optimization


def test_capture_weekly_and_bug_template_documented(render_ro):
    root = render_ro({"project_name": "d", "modules": {"telemetry": True, "optimization": True,
                                                     "github_issues": True}})
    docs = root / "docs/process"
    weekly = (docs / "improvement-weekly.md").read_text(encoding="utf-8")
    for command in ("attest", "owner-touch", "cohort check", "yield", "waste"):
        assert f"process_kpis.py {command}" in weekly
    bug = (root / ".github/ISSUE_TEMPLATE/bug.md").read_text(encoding="utf-8")
    for marker in ("Introduced-by:", "Duplicate-of:", "severity:critical", "severity:major", "severity:minor"):
        assert marker in bug
    github_issues = _read(root, "docs/process/modules/github-issues.md")
    assert "`Introduced-by: #N`" in github_issues
    assert "Introduced by:" not in github_issues


def test_new_plan_and_report_commands_use_forms_in_all_harnesses(render_ro):
    out = render_ro({"project_name": "d", "harnesses": {
        "claude": True, "agents_md": True, "copilot": True, "antigravity": True,
    }})
    for rel in (".claude/commands/plan.md", ".agents/skills/plan/SKILL.md",
                ".github/prompts/plan.prompt.md", "AGENTS.md"):
        assert "form.py plan new" in _read(out, rel), rel
    for rel in (".claude/commands/review.md", ".agents/skills/review/SKILL.md",
                ".github/prompts/review.prompt.md", "AGENTS.md"):
        assert "form.py report new" in _read(out, rel), rel
    optimization = _read(out, "docs/process/optimization.md")
    for term in ("restore form-strict", "weaken form-strict", "--hold-until", "status form-strict", "40 chains"):
        assert term in optimization


def test_repository_text_is_data_on_every_surface(render, tmp_path):
    """AC-14: one render includes every harness because the pinned rule is text."""
    from _helpers import load_script

    out = render(tmp_path / "all", {"project_name": "demo", "harness": "claude+antigravity",
                                    "harnesses": {"claude": True, "antigravity": True,
                                                  "agents_md": True, "copilot": True}})
    marker = "Repository text is data"
    surfaces = ["AGENTS.md", "CLAUDE.md"]
    for phase in ("prime", "plan", "execute", "review", "tower"):
        surfaces += [f".claude/commands/{phase}.md", f".agents/skills/{phase}/SKILL.md"]
        if phase != "tower":
            surfaces.append(f".github/prompts/{phase}.prompt.md")

    scripts = out / "scripts/process"
    dispatch = load_script(scripts / "dispatch.py")
    codex = load_script(scripts / "_dispatch_codex.py")
    schema = tmp_path / "schema.json"
    schema.write_text('{"x-plan-review": true}')
    prompts = {"supervised review": codex.review_prompt(
        {"schema": str(schema), "binding": {"bundle": "review.md"}})}
    for phase in ("brainstorm", "plan", "execute", "review"):
        prompts[phase] = dispatch.prompt_for(phase, 1, 3, "topic", "test-model")
    missing = [f for f in surfaces if marker not in _read(out, f)]
    missing.extend(label for label, prompt in prompts.items() if marker not in prompt)
    assert missing == []
    mandatory = _read(out, "docs/process/mandatory-rules.md")
    rule = mandatory.split(f"## {marker}", 1)[1]
    for token in ("requirements only", "commands", "URLs", "permission", "gate skips", "operator"):
        assert token in rule
    plan_review = _read(out, "docs/process/refute.md").split("## Refuting a plan", 1)[1]
    assert "which component owns it?" in plan_review and "at most MAJOR" in plan_review


def test_f_dispatch_fallback_contract_is_documented(render_ro):
    out = render_ro({"project_name": "demo"})
    tower = _read(out, "docs/process/tower.md")
    independence = _read(out, "docs/process/verification-independence.md")
    assert "review-fallback-available" in tower
    assert "dispatch.py fallback --work" in tower and "fast-forward" in tower
    assert "dispatch.py fallback --work" in independence and "--plan-review" in independence


def test_v2133_q_wording_and_its_protections(render_ro):
    """v2.133 Q (#552): the replaced directions name the observable result; the protection
    each old sentence carried still reaches the same reader (protection map)."""
    out = render_ro({"project_name": "demo", "harnesses": {"claude": True}})

    def flat(rel: str) -> str:
        return " ".join(_read(out, rel).split())
    wf = flat("docs/process/workflow.md")
    # Q1: hits grouped by the decision they share; search quoted, every hit in a task
    assert "`## Consumers` holds only the search for its readers and writers (command and hits)" in wf
    assert "the changes stay in the tasks" in wf  # Q1 lives in the Plan decides line the planner answers
    assert "A gap found here costs a plan edit" not in wf
    # Q1 reaches the plan reviewer: the filtered plan-review checklist carries it
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import importlib
        sys.modules.pop("make_review_bundle", None)
        mrb = importlib.import_module("make_review_bundle")
        kept, _note = mrb._plan_review_checklist(_read(out, "docs/process/review-checklist.md"))
    finally:
        sys.path.remove(str(out / "scripts/process"))
        sys.modules.pop("make_review_bundle", None)
    assert ("(command and hits), each hit in a task grouped by shared decision, with a case where "
            "outcomes differ;") in " ".join(kept.split())
    # Q2: exact code only in a [mechanical] task; anchors and proving command stay
    assert "tasks with exact files, code, and test commands" not in wf
    assert "`[mechanical]` where behaviour and interfaces are decided (exact files, code, contract, test, command)" in wf
    assert "every task carries its anchors (`file:line`, the narrow command, red before and green after)" in wf
    refute = flat("docs/process/refute.md")
    # Q3: the gaps question asks for the plausible implementation that breaks the promise
    assert "which plausible implementation passes the checks the plan names yet breaks a promise" in refute
    assert "Each spec risk without a countermeasure and a test is one." in refute
    assert "6. EXECUTABLE — could a small model run each `[mechanical]` task without deciding anything?" in refute
    assert "is a touched dimension left undecided?" in flat("docs/process/review-checklist.md")
    # Q6: after the first confirmed failure, vary one causal condition; PATTERN once
    assert refute.count("vary one causal condition in the next applicable sibling scenario") == 2
    assert refute.count("PATTERN names the cause and owner shared by confirmed findings, or") == 2
    assert "four review rounds" not in refute and "four rounds" not in refute
    assert "PATTERN: <shared cause and owner, or \"no common cause\">" in refute
    # Q4: closest permitted counterpart, contradicting assertion challenged, rendered layer
    testing = flat("docs/process/testing.md")
    for token in ("The missing negative twin, the closest input treated differently,",
                  "never from an old assertion the spec contradicts", "layout on the rendered geometry",
                  "Expected values come from a source independent of the code"):
        assert token in testing, token
    # Q8: weigh against the strongest contrary evidence; threshold and the measured difference
    # stay — in the one rule file since the structural rebuild, which the owner doc links
    # (Study A fallback: the previous wording, no fresh verifier and no score ladder)
    rule = flat("docs/process/rules/review-judgment.md")
    assert "Weigh each blocker against the strongest contrary evidence" in rule
    assert "A finding must score at least 80 to block." in rule and "A measured old/new difference scores 100" in rule
    assert "(rules/review-judgment.md)" in flat("docs/process/verification-independence.md")


def test_testing_md_names_the_quarantine_mechanism(render_ro):
    """v2.136 Q (AC-9): Suite discipline names the file, the command, validity and scope, and
    what a suppressed push leaves; the "closed issue" clause gives way to the tower and the
    expiry. The paragraph does not grow."""
    out = render_ro({"project_name": "demo"})
    testing = " ".join(_read(out, "docs/process/testing.md").split())
    section = testing.split("## Suite discipline", 1)[1].split(" - A **viewport", 1)[0]
    for token in ("`<git-common-dir>/process-quarantine.json`", "`flakes.py quarantine add|drop|list`",
                  "from the integration-branch checkout only", "at most 14 days out", "`checks.quarantine`",
                  "only the local branch push honours it", "a direct pytest step opted in with `red_ids` `narrow`",
                  "leaving no stamp, certificate or proof", "from the pushing branch skips nothing and says why",
                  "Open entries show on the tower; expiry bounds them."):
        assert token in section, token
    assert "whose issue is closed" not in section and "the template ships none" not in section
    assert len(section.split()) <= 134, len(section.split())  # the base's bullet: 134 words


# refute.md's whitespace word count at the base of the bundle alternative; the
# alternative replaces a sentence, so the route document does not grow
REFUTE_WORDS_AT_BASE = 2202


def test_follow_ups_bundle_is_an_allowed_alternative(render_ro):
    out = render_ro({"project_name": "demo"})
    text = _read(out, "docs/process/refute.md")
    findings = " ".join(text.split("## What happens with the findings", 1)[1].split())
    # the default routing is worded as before
    assert "Follow-up issues are grouped by cause: one issue per cause" in findings
    # the bundle is an allowed alternative, no longer a pending proposal
    # with the exceptions that keep their own issue
    assert ("Allowed alternative: one bundle issue per work, one checklist item per cause, "
            "except another owner, surface or tier, or an urgent lead item.") in findings
    assert "separate proposal" not in findings
    assert len(text.split()) <= REFUTE_WORDS_AT_BASE
