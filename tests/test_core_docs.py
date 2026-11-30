import re
import subprocess
import sys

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


def test_core_docs_present_and_clean(render_ro):
    out = render_ro( {"project_name": "demo"})
    for rel in CORE:
        p = out / "docs/process" / rel
        assert p.is_file(), rel
        text = p.read_text()
        assert not re.search(r"{{|{%|{#", text), f"jinja leak in {rel}"
        for k in KENNI:
            assert k not in text, f"kenni-specific '{k}' leaked in {rel}"


def test_start_here_names_anchor_discriminator(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/start-here.md").read_text()
    assert "## Anchors" in text
    assert "drift" in text and "refactor" in text  # the discriminator, reword-robust
    assert "per subtree" in text or "per-area anchors" in text  # scaling note


def test_review_checklist_covers_security_sink(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/review-checklist.md").read_text()
    assert "## Security" in text
    assert "redirect" in text and "sink" in text  # the untrusted-input-to-sink class
    assert "one owner" in text.lower()  # design/one-owner question
    assert "## Performance" in text and "N+1" in text  # performance dimension
    assert "## Observability" in text and "fail fast" in text  # ops dimension


def test_risk_tiers_recognition_questions(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/risk-tiers.md").read_text()
    assert "Recognizing your tier" in text
    assert "persistence" in text and "untrusted" in text


def test_verification_independence_names_enforcement_gate(render_ro):
    # SP19: the attestation is gated, not just prose. The doc must name the gate,
    # the arithmetic, and the presence check — and stay honest that identity is
    # attested, not machine-verified.
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/verification-independence.md").read_text()
    assert "## Enforcement" in text
    assert "check_review.py" in text
    assert "REVIEW" in text and "single-family" in text
    assert "review-waived" in text
    assert "attested" in text  # identity truthfulness stays attested


def test_mandatory_rules_rule7_names_gated_attestation(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/mandatory-rules.md").read_text()
    assert "REVIEW" in text and "attestation" in text
    assert "review-waived" in text


def test_journal_state_plans_documents_tier_field_and_review_record(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/journal-state-plans.md").read_text()
    assert "tier: N" in text  # machine-readable plan tier field
    assert "## Review attestations" in text
    assert "REVIEW work=" in text
    assert "independence" in text


def test_journal_state_plans_has_discovered_work_inbox(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/journal-state-plans.md").read_text()
    assert "## Discovered work (inbox)" in text
    assert ".process-work/inbox.md" in text
    assert "not scope-crept" in text or "captured" in text


def test_journal_state_plans_documents_plan_issue_field(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/journal-state-plans.md").read_text()
    assert "issue: <ref>" in text  # optional plan issue link
    assert "issue-before-code" in text
    assert "issue-waived" in text


def test_mandatory_rules_names_decision_records_and_patch_count(render_ro):
    # rule 4 must anchor the decision-record duty and the increment-vs-rewrite
    # call, otherwise significant non-feature decisions have no home and the
    # third-patch trap stays unguarded.
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/mandatory-rules.md").read_text()
    assert "Decision Record" in text
    assert "product" in text and "process" in text  # decisions are typed, not just architecture
    assert "increment vs. rewrite" in text.lower() or "increment vs rewrite" in text.lower()
    assert "third patch" in text.lower()
    # the question comes at the SECOND hit on the same spot, recorded before the next patch
    assert "second fix" in text.lower() and "decision" in text.lower()
    # Kenni #2411: rebuilding is an option from the second finding, and the
    # element is named by its cause, not its file
    flat = " ".join(text.split())
    assert "options include rebuilding the owning layer beside fix / merge / scope" in flat
    assert "Name the element by its cause (the behaviour or invariant), not by the file it lives in" in flat
    assert "counted per file" in flat


def test_start_here_reads_decision_records_before_planning(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/start-here.md").read_text()
    assert "Decision Records" in text
    assert "before planning" in text
    assert "the code that assumes it" in text  # new decision recorded before its code


def test_workflow_phases_wire_decision_records(render_ro):
    # SP30 audit finding: workflow.md is the phase SSOT every command points at,
    # yet it never mentioned decision records — an agent following /plan never
    # met the rule-4 duty. Each cycle phase must now carry its decision hook.
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/workflow.md").read_text()
    brainstorm = text.split("## Brainstorm")[1].split("## Plan")[0]
    plan = text.split("## Plan")[1].split("## Execute")[0]
    execute = text.split("## Execute")[1].split("## Review")[0]
    review = text.split("## Review")[1].split("## Quick")[0]
    assert "decision records" in brainstorm  # read as constraints before design
    assert "supersession" in brainstorm
    assert "decision records" in plan        # plan names its decision context
    assert "decision record" in execute      # mid-build decision stops the task
    assert "record it as a decision record first" in execute
    # pin the enumeration itself, not a bare substring — 'decisions' surviving
    # elsewhere in the section must not mask its removal from the category list
    assert "design, decisions, product frame, tests" in review


def test_review_checklist_has_decisions_section(render_ro):
    # the gate can only check records that exist; the review is the one point
    # a MISSING or contradicted or silently-obsoleted record can be caught —
    # so the checklist must ask.
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/review-checklist.md").read_text()
    assert "## Decisions" in text
    # scope to the section — the same words elsewhere in the file must not
    # mask deletion of the actual bullets
    section = text.split("## Decisions")[1].split("## Tests")[0]
    assert "no decision record" in section            # missing record
    assert "contradict" in section and "Accepted" in section  # conflict with endorsed
    assert "obsolete in practice" in section          # silent obsolescence
    assert "supersede it in the same change" in section


def test_workflow_phases_wire_product_frame(render_ro):
    # SP31: the frame only gives direction if the phases read it — brainstorm
    # as constraint, plan names the goal served, review's category list carries it
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/workflow.md").read_text()
    brainstorm = text.split("## Brainstorm")[1].split("## Plan")[0]
    plan = text.split("## Plan")[1].split("## Execute")[0]
    review = text.split("## Review")[1].split("## Quick")[0]
    assert "PRODUCT.md" in brainstorm
    assert "violates a non-goal" in brainstorm
    assert "PRODUCT.md" in plan and "product-neutral" in plan
    assert "design, decisions, product frame, tests" in review


def test_review_checklist_has_product_frame_section(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/review-checklist.md").read_text()
    assert "## Product frame" in text
    section = text.split("## Product frame")[1].split("## Tests")[0]
    assert "serve a stated goal" in section
    assert "violate a non-goal" in section
    assert "silent drift" in section


def test_anchors_and_prime_point_at_product_frame(render_ro):
    out = render_ro( {"project_name": "demo",
                            "harnesses": {"claude": True, "agents_md": True,
                                          "copilot": True}})
    for rel in ["CLAUDE.md", "AGENTS.md", ".github/copilot-instructions.md",
                ".claude/commands/prime.md", ".github/prompts/prime.prompt.md"]:
        assert "PRODUCT.md" in (out / rel).read_text(), f"{rel} misses the frame pointer"


def test_start_here_creates_frame_in_init_dialogue(render_ro):
    # user requirement: initial creation happens in the init/brainstorm dialogue
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/start-here.md").read_text()
    assert "primary artifact is the product frame" in text
    assert "status:` to `onboarded" in text
    assert "not as a separate chore" in text


def test_plan_format_names_decision_context(render_ro):
    # a Tier 2+ plan names the records it read and any record it entails —
    # a prose duty judged at review, honestly labeled as ungated.
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/journal-state-plans.md").read_text()
    assert "decision context" in text
    assert "new or superseded record" in text
    # whitespace-normalized: the phrase wraps across a line break in the source
    assert "deliberately not gated fields" in " ".join(text.split())


def test_decision_record_template_has_type_axis_and_intent_atomicity(render_ro):
    # the generalized decision record must carry the Type axis and state that
    # Intent is exactly one value per record (the atomicity forcing function).
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/adr/template.md").read_text()
    assert "## Type" in text
    for t in ["architecture", "product", "process"]:
        assert t in text, t
    assert "one Intent per record" in text or "single value" in text
    assert "split it" in text


def test_decision_records_readme_generalized_and_token_kept(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/adr/README.md").read_text()
    assert "Decision Records" in text
    assert "product" in text and "process" in text  # not architecture-only
    assert "ADR-NNNN" in text or "adr-NNNN" in text  # reference token preserved


def test_mandatory_rules_required_headings(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/mandatory-rules.md").read_text()
    for h in [
        "Verification before assertion",
        "Plan before substantive work",
        "One owner per behavior",
        "Root cause before symptom",
        "Atomic commits",
        "Code is written to be read",
    ]:
        assert h in text, h


def test_risk_tiers_matrix(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/risk-tiers.md").read_text()
    for t in ["Tier 0", "Tier 1", "Tier 2", "Tier 3"]:
        assert t in text, t
    assert "Tier 4" not in text, "scale collapsed to 0–3; Tier 4 must be gone"


def test_start_here_guides_greenfield_and_brownfield(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/start-here.md").read_text()
    for required in [
        "## First run",
        "## LLM-guided onboarding",
        "## Greenfield start",
        "## Brownfield start",
        "Question",
        "Question compass",
        "do not invent",
        "ARCHITECTURE.md",
        "docs/process/feature-registry/",
        "scripts/process/gate_runner.py",
        ".process-work/",
    ]:
        assert required in text, required


def test_start_here_stack_compass_covers_layers_and_proposal_mode(render_ro):
    # the tech dialogue must decompose the stack into the concrete layers and
    # instruct the LLM to propose confirmed options where the user has no
    # preference — otherwise proposals depend on the model's temperament, not
    # on the process.
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/start-here.md").read_text()
    for required in [
        # the stack layers
        "Frontend", "Backend", "Storage", "API/communication", "Deployment",
        # proposal mode: derive options, name trade-offs, confirm
        "proposal mode", "trade-offs", "recommendation",
        # the API answer points at contract-first (mandatory rule 3)
        "mandatory rule 3",
        # confirmed fundamentals land in the existing decision mechanics
        "ADR",
    ]:
        assert required in text, required


def test_journal_state_plans_shards_journal_and_names_parallel_efforts(render_ro):
    # the journal must be shardable per branch (the one shared-per-day working-memory
    # file otherwise conflicts under parallel efforts), and the serialized-integration
    # trade-off must be named so the rebase-and-re-gate cost is understood, not a surprise.
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/journal-state-plans.md").read_text()
    assert ".process-work/journal/<branch-slug>/YYYY-MM-DD.md" in text  # per-branch shard
    assert "## Parallel efforts" in text
    assert "serialized" in text.lower()  # integration is serialized by design


def test_commits_doc_names_isolation_invariant_and_both_merge_routes(render_ro):
    # branches are the default and hosted PR/MR merging is a first-class route;
    # a worktree is one isolation option, not a mandate — otherwise the doc is
    # unfollowable in environments with protected branches or fresh clones.
    out = render_ro( {"project_name": "demo"})
    text = " ".join((out / "docs/process/commits.md").read_text().split())
    assert "feature branch" in text.lower()
    assert "worktree" in text.lower()             # still named as an option...
    assert "one isolation technique" in text      # ...but explicitly not a mandate
    assert "--ff-only" in text                    # local route
    assert "pull/merge request" in text           # hosted route
    assert "process-gates" in text                # CI job is part of the hosted gate
    assert "one logical change per PR" in text    # squash-merge adaptation


def test_adr_template_has_intent_axis(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/adr/template.md").read_text()
    assert "## Intent" in text
    for v in ["keep", "change-planned", "tolerated"]:
        assert v in text, v


def test_kernel_file_always_rendered(render_ro):
    # SP34: the neutral kernel source must render even with no harness adapters,
    # so a brownfield skip-CLAUDE.md install can still obtain the kernel
    out = render_ro( {"project_name": "demo",
                            "harnesses": {"copilot": False, "agents_md": False}})
    k = out / "docs/process/kernel.md"
    assert k.is_file()
    text = k.read_text()
    assert "<!-- KERNEL:START -->" in text and "<!-- KERNEL:END -->" in text
    assert "Mandatory rules" in text and "Tier routing" in text


def test_verification_independence_tier1_is_self_check(render_ro):
    # SP34: Tier 0-1 is the self-check band; Tier 2 is the first independent tier
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/verification-independence.md").read_text()
    assert "Tier 0–1" in text and "self-check" in text
    assert "Tier 2" in text and "read-only bundle" in text


def test_anchor_lists_active_module_docs(render_ro):
    # SP35: 8 of 12 module docs had no pointer anywhere — an agent discovered
    # binding rules only via CI failure. The anchor now lists exactly the active
    # modules' docs (render-time, zero-drift).
    out = render_ro( {"project_name": "demo",
                            "modules": {"feature_registry": True, "github_issues": True,
                                        "telemetry": True}})
    text = (out / "CLAUDE.md").read_text()
    assert "docs/process/modules/feature-registry.md" in text
    assert "docs/process/modules/github-issues.md" in text
    assert "docs/process/modules/telemetry.md" in text
    # an inactive module's doc is NOT listed
    assert "docs/process/modules/sbom.md" not in text


def test_anchor_no_module_list_when_none_active(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "CLAUDE.md").read_text()
    assert "docs/process/modules/" not in text  # no empty list header


def test_start_here_has_artifact_routing_table(render_ro):
    # SP35 / cold-start #12: a single which-artifact-when router
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/start-here.md").read_text()
    assert "## Which artifact when" in text
    for home in ["adr-NNNN", "PRODUCT.md", "STORY-NNNN", "inbox.md", "reviews/"]:
        assert home in text


def test_start_here_names_mid_size_trap(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/start-here.md").read_text()
    assert "mid-size" in text
    assert "decision-records" in text and "product-frame" in text  # the 3 core gates


def test_parallel_efforts_names_ssot_collisions(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/journal-state-plans.md").read_text()
    assert "Story-ID space" in text and "duplicate-id check fails" in text
    assert "PRODUCT.md" in text and "auto-merges" in text
    assert "Campaign parent" in text


def test_tier_banding_consistent_across_docs(render_ro):
    # SP34-review F1: risk-tiers.md's "Verification scales too" paragraph
    # contradicted verification-independence.md and the gate by still banding
    # Tier 1 with a fresh bundle review. Pin the SSOT-wide consistency.
    out = render_ro( {"project_name": "demo"})
    rt = (out / "docs/process/risk-tiers.md").read_text()
    vi = (out / "docs/process/verification-independence.md").read_text()
    assert "Tier 1–2 a fresh process" not in rt
    assert "Tier 0–1 an in-context self-check" in rt
    assert "Tier 0–1" in vi and "self-check" in vi


# --- SP51: state-of-the-art gap docs -----------------------------------------


def test_testing_doc_carries_the_methodology(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/testing.md").read_text()
    # shape, beyond-happy-path patterns, and the coverage honesty
    assert "Unit" in text and "Integration" in text and "end-to-end" in text.lower()
    assert "Property-based" in text
    assert "Regression pins" in text
    assert "mutation testing" in text.lower()
    assert "no universal threshold\ngate" in text.lower() or "no universal threshold gate" in text.lower()
    assert "flaky test is a defect" in text
    # wired: rule 5 points here, the checklist asks the shape question
    rules = (out / "docs/process/mandatory-rules.md").read_text()
    assert "docs/process/testing.md" in rules
    checklist = (out / "docs/process/review-checklist.md").read_text()
    assert "testing.md" in checklist


def test_e2e_evidence_is_risk_based_not_a_per_feature_count(render_ro):
    out = render_ro( {"project_name": "demo"})
    testing = " ".join((out / "docs/process/testing.md").read_text().split())
    checklist = " ".join((out / "docs/process/review-checklist.md").read_text().split())
    # the rigid count is gone everywhere it was repeated
    for text in (testing, checklist):
        assert "floor AND ceiling" not in text
        assert "one end-to-end proof" not in text
    assert "E2E evidence is risk-based, not counted per feature" in testing
    assert "One test may serve several features" in testing
    assert "cheapest sufficient level" in testing
    assert "The rule is no reason to delete tests" in testing
    # the two worked examples: covered contract -> no duplicate; second flow not excluded
    assert "so no duplicate E2E test is written" in testing
    assert "no count limit excludes it" in testing
    assert "changed critical contract" in checklist and "fitting evidence of its actual effect" in checklist
    assert "a contract already covered needs no duplicate E2E test" in checklist


def test_bound_review_and_fresh_checkout_contracts_render(render_ro):
    out = render_ro( {"project_name": "d", "modules": {"git_hooks": True}})
    verification = (out / "docs/process/verification-independence.md").read_text()
    journal = (out / "docs/process/journal-state-plans.md").read_text()
    workflow = (out / "docs/process/workflow.md").read_text()
    testing = (out / "docs/process/testing.md").read_text()

    assert "REVIEW_ARTIFACT base=<git-sha> head=<git-sha>\n" in verification
    assert "diff=<sha256>" not in journal.split("| field |")[0]  # v2.53: no digest is written
    assert "base=<git-sha> head=<git-sha>\n" in journal
    assert "final rebase" in workflow
    assert "the bundle's reviewed range" in workflow
    # v2.94 A2: the plan archives after the pass, in a commit of its own — as attest and
    # finish do; bookkeeping after the bundle costs no new round
    flat = " ".join(workflow.split())
    assert ("**final rebase → finalize the plan → build the bundle → independent review (REVIEW "
            "line to the journal with the bundle's reviewed range, written by `attest.py`) → "
            "archive the plan in a commit of its own → integrate**") in flat
    assert "finalize and archive the plan" not in flat
    assert ("Changing code or the reviewed diff after the bundle loops back to a new bundle and "
            "review; bookkeeping under `.process-work/`") in flat
    commits = " ".join((out / "docs/process/commits.md").read_text().split())
    assert ("**Local:** **archive the plan** → fetch → rebase → gate → `merge --ff-only` → push"
            in commits)
    assert "fresh checkout" in testing
    assert ".venv" in testing and "node_modules" in testing
    assert "reproducible bootstrap" in testing

    active_routing = "\n".join(
        [
            (out / "docs/process/risk-tiers.md").read_text(),
            workflow,
            *(path.read_text() for path in (out / ".claude/commands").glob("*.md")),
        ]
    )
    assert "governance-only" not in active_routing


def test_releases_doc_carries_the_ritual(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/releases.md").read_text()
    assert "MAJOR" in text and "MINOR" in text and "PATCH" in text
    assert "CHANGELOG.md" in text
    assert "Tag the commit that lands on the main branch" in text
    assert "immutable" in text  # tags never move
    # a rebase moves the template baseline the acknowledgment binds (Kenni #2352);
    # a main that left the update alone carries it (#262)
    assert "acknowledge again" in text and "fingerprint" in text
    # v2.94: a clean rebase carries the review too (the gate compares content)
    flat = " ".join(text.split())
    assert "but not a review" not in flat
    assert "A rebase carries the acknowledgment and the review where it applies cleanly" in flat
    assert "a conflict resolution, or a main that touches the update's paths, needs a new round" in flat
    assert "the reviewed head must be reachable in the clone" in flat
    assert "holds only at its own baseline" in text
    # verification's runtime needs are named, not discovered in a failing gate (#161)
    assert "uvx" in text and "PyYAML" in text and "network" in text
    # wired from commits.md
    commits = (out / "docs/process/commits.md").read_text()
    assert "docs/process/releases.md" in commits


def test_the_weekly_pass_weighs_the_process_share_against_its_limit(render_ro):
    # v2.97 B5 (#416): the mandate's limit reaches the one action of the week
    out = render_ro( {"project_name": "demo"})
    weekly = (out / "docs/process/improvement-weekly.md").read_text()
    inputs = " ".join(weekly.split("## Inputs", 1)[1].split("## Steps", 1)[0].split())
    assert "process_kpis.py share" in inputs and "process_kpis.py intake" in inputs
    assert "steering.process_share_max" in inputs and "process_share_window_weeks" in inputs
    step4 = " ".join(weekly.split("4. **Rank one action.**", 1)[1].split("5. **", 1)[0].split())
    assert "over the limit" in step4 and "why not" in step4, step4
    seen = next(ln for ln in weekly.splitlines() if ln.startswith("- Seen:"))
    assert "share" in seen and "weeks" in seen, seen


def test_template_updates_go_by_the_cadence_and_required_at_once(render_ro):
    # v2.97 B6 (#415 AC-3/4): batch by the mandate's cadence, a [required] change at once
    out = render_ro( {"project_name": "demo", "harnesses": {"claude": True}})
    releases = " ".join((out / "docs/process/releases.md").read_text().split())
    when = releases.split("**When to update.**", 1)[1].split("**", 1)[0]
    assert "steering.kit_update_cadence_days" in when and "--dry-run" in when, when
    assert "`[required]` change at once" in when, when
    steward = (out / ".claude/commands/steward.md").read_text()
    housekeeping = " ".join(steward.split("## Housekeeping", 1)[1].split("\n## ", 1)[0].split())
    assert "kit_update_cadence_days" in housekeeping and "template_update.py --dry-run" in housekeeping
    assert "`[required]` change at once" in housekeeping, housekeeping


def test_threat_question_at_tier3(render_ro):
    out = render_ro( {"project_name": "demo"})
    checklist = (out / "docs/process/review-checklist.md").read_text()
    assert "what could an attacker do" in checklist.lower()
    assert "trust boundary" in checklist
    workflow = (out / "docs/process/workflow.md").read_text()
    assert "what could an attacker do" in workflow.lower()


def test_design_asks_the_failure_question_before_the_review_does(render_ro):
    """Downstream blockers came from the draft more than from fixes (6 of 10), clustered on
    fail-open defaults, missing expiry and forbidden transitions — the design answers them
    where the risk calls for it, in sections that other work omits (no new form)."""
    out = render_ro( {"project_name": "demo"})
    design = (out / "docs/process/design-template.md").read_text()
    assert "## Threat question (Tier 3)" not in design
    question = design.split("## Threat and failure question", 1)[1].split("\n## ", 1)[0]
    for scope in ("Tier 3", "Tier 2 for gate code, data loss, authorization, migration, concurrency"):
        assert scope in question, scope
    assert "fail open" in question and "missing or unresolved input read as" in question
    assert "docs/process/failure-catalog.md" in question
    transitions = design.split("## Transitions (state machines and event-driven work only)", 1)[1]
    transitions = transitions.split("\n## ", 1)[0]
    assert "forbidden transitions" in transitions and "expires" in transitions
    assert "Other work omits this section." in transitions
    assert "names the probe that confirmed it" in design
    workflow = (out / "docs/process/workflow.md").read_text()
    assert "threat and failure question (`design-template.md`)" in workflow
    assert "Tier 3 threat question" not in workflow
    plan = (out / ".claude/commands/plan.md").read_text()
    assert "a change to how a" in plan and "fact is computed" in plan and "one owner" in plan
    testing = (out / "docs/process/testing.md").read_text()
    assert "append and replay give the same state" in testing and "one refresh\n  equals two" in testing
    craft = (out / "docs/process/code-craft.md").read_text()
    assert "Append and replay share one function" in craft
    assert "Make illegal states unrepresentable" in craft


def test_what_each_round_judges_has_one_owner_the_bundle_carries(render_ro):
    """Tier-3 work ran 3-7 rounds downstream, and blockers held back in round 1 or
    re-introduced by a fix each cost one — the rule lives once in
    verification-independence.md; /review points there and the bundle preamble
    carries the same words to the reviewer."""
    out = render_ro( {"project_name": "demo"})
    vi = (out / "docs/process/verification-independence.md").read_text()
    rule = " ".join(vi.split("**What each round judges.**", 1)[1].split("\n\n", 1)[0].split())
    for phrase in ("Round 1 names every blocker, not the first — a blocker held back is a round",
                   "re-checks the fixed failure class everywhere it can recur",
                   "changed a contract, the architecture or the risk scope"):
        assert phrase in rule, phrase
    # the bundle's constants, their string literals joined as Python joins them
    src = re.sub(r'"\s*\n\s*"', "", (out / "scripts/process/make_review_bundle.py").read_text())
    for phrase in ("Name every blocker you find, not the first — a blocker held back is a round",
                   "re-check the fixed failure class everywhere it can recur",
                   "changed a contract, the architecture or the risk scope"):
        assert phrase in src, phrase
    review = (out / ".claude/commands/review.md").read_text()
    assert '"What each\n  round judges"' in review
    assert "Later rounds judge the fix, not the whole branch again" not in review
    # a block writes its report: the next delta needs the open findings
    assert "A `block` verdict always\nhas findings, so it always writes the report" in review


def test_a_delta_is_a_reading_aid_at_every_tier(render_ro):
    """v2.53: a Tier 3 delta needed an anchoring full round and a containment check of
    its files; both are gone — the verdict binds the whole branch either way."""
    out = render_ro( {"project_name": "demo", "modules": {"speckit": True}})
    vi = (out / "docs/process/verification-independence.md").read_text()
    rule = " ".join(vi.split("**What each round judges.**", 1)[1].split("\n\n", 1)[0].split())
    assert "`DELTA_TOUCHES`" in rule and "ask" in rule and "full bundle" in rule
    assert "unbroken chain of Tier 3 delta REVIEWs" not in rule
    flat = " ".join(vi.split())
    assert "the verdict vouches for all of it" in flat
    review = " ".join((out / ".claude/commands/review.md").read_text().split())
    assert "Tier 3 gets a full bundle every round" not in review
    assert ("a delta round re-runs the lenses whose prior report has an open finding or names a "
            "file in the bundle's `DELTA_TOUCHES` line, plus the attesting reviewer") in review
    refute = " ".join((out / "docs/process/refute.md").read_text().split())
    assert "A delta re-review asks for a new line only when the delta touches gate code" in refute
    assert "a Tier 3 fix round outside gate code asks none" in refute
    workflow = " ".join((out / "docs/process/workflow.md").read_text().split())
    assert "Tier 3 re-reviews in full every round" not in workflow
    plan = " ".join((out / ".claude/commands/plan.md").read_text().split())
    assert "split along contracts into stacked plans (*phase-of*)" in plan


def test_branch_lifetime_guidance(render_ro):
    out = render_ro( {"project_name": "demo"})
    commits = (out / "docs/process/commits.md").read_text()
    assert "days, not weeks" in commits


def test_platform_hygiene_in_onboarding_dor(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/start-here.md").read_text()
    assert "secret scanning" in text and "push protection" in text
    assert "Dependabot" in text
    # honest framing: platform services, not hermetic gates
    assert "not hermetic gates" in text


def test_workflow_carries_spike_path(render_ro):
    # SP53: open-ended work has a named path — timeboxed, knowledge out,
    # never product code, follow-up re-enters the normal cycle
    out = render_ro( {"project_name": "d"})
    text = (out / "docs/process/workflow.md").read_text()
    assert "## Spike" in text
    assert "timebox" in text
    assert "knowledge, never product\ncode" in text or "never product code" in text
    assert "re-enters through the normal cycle" in text


def test_refute_scales_with_the_tier_and_checks_owner_first(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/refute.md").read_text()
    # the scale: one row per tier, gate code at any tier
    for row in ("| 0 | none |", "| 1 | optional", "| 2 | no separate run: the review itself works "
                "through the brief", "| 3, and gate code at any tier |"):
        assert row in text, row
    # Tier 2 runs a separate refute only where the plan names data loss or concurrency
    tier2 = text.split("| 2 |", 1)[1].split("\n", 1)[0]
    assert "names data loss or concurrency" in tier2 and "answers it in its report" in tier2
    # the brief, in its order: owner, fail-open, edge cases, evidence
    brief = text.split("## The brief", 1)[1]
    order = [brief.index(k) for k in ("1. OWNER", "2. FAIL-OPEN", "3. EDGE CASES", "4. EVIDENCE")]
    assert order == sorted(order)
    assert "differential test" in text and "NEW" in brief and "PRE-EXISTING" in brief
    # after the findings, one line on the pattern across them — the rewrite a fix round needs
    # is visible there, not in the fourth round (downstream: four rounds, one cause)
    assert brief.index("PATTERN") > brief.index("4. EVIDENCE")
    assert "no common cause" in brief
    checks = text.split("## What the refuter checks", 1)[1].split("\n## ", 1)[0]
    assert "pattern" in checks.lower() and "one owner" in checks
    assert "docs/process/failure-catalog.md" in brief  # the edge cases have one home
    # a second owner blocks at every tier unless a DECISION names why
    assert "blocks at every tier" in text and "DECISION" in text


def test_failure_catalog_is_the_one_home_of_the_edge_cases(render_ro):
    """Review clusters downstream (a second reader of a fact, fail-open defaults, missing
    expiry, replay parity) recurred because the classes lived only in the refuter's brief —
    one catalog that design, build, refute and review all point to, rendered in every profile."""
    out = render_ro( {"project_name": "demo", "modules": {"doc_drift_gate": True}})
    catalog = (out / "docs/process/failure-catalog.md").read_text()
    for cls in ("**Names:**", "**Git refs and deletion:**", "**Empty, missing, equal:**",
                "**Rename, move, mode:**", "**Conflicts without markers:**", "**Filesystem:**",
                "**Text as rendered:**", "**Environment:**", "**Forged environment variables:**",
                "**Guessed external-tool behaviour:**", "**A second reader of the same fact:**",
                "**Fail-open defaults:**", "**Stale mapping and expiry:**",
                "**Forbidden transitions:**", "**Replay parity:**", "**Event ordering:**",
                "**Confidentiality in outputs:**"):
        assert cls in catalog, cls
    assert "adds the class" in catalog
    # moved, not copied: the old home keeps a pointer only
    refute = (out / "docs/process/refute.md").read_text()
    assert "## Edge-case catalogue" not in refute and "**Names:**" not in refute
    for rel in ("docs/process/refute.md", "docs/process/review-checklist.md",
                "docs/process/design-template.md", ".claude/commands/execute.md",
                "scripts/process/make_review_bundle.py"):
        assert "docs/process/failure-catalog.md" in (out / rel).read_text(), rel
    # the owners it names resolve: doc-drift checks every `path::symbol` pointer
    r = subprocess.run([sys.executable, str(out / "scripts/process/check_doc_drift.py"), str(out)],
                       capture_output=True, text=True)
    assert r.returncode == 0, r.stdout + r.stderr
    minimal = render_ro( {"project_name": "demo", "harnesses": {"claude": False}})
    assert (minimal / "docs/process/failure-catalog.md").is_file()


def test_review_command_and_checklist_name_the_second_owner_block(render_ro):
    out = render_ro( {"project_name": "demo"})
    review = (out / ".claude/commands/review.md").read_text()
    assert "Attack before or within round 1, by tier" in review and "A second owner blocks" in review
    checklist = (out / "docs/process/review-checklist.md").read_text()
    assert "differential test" in checklist and "blocks at every tier" in checklist
    # the refute table has one owner; the tier, independence and review docs point to it
    tiers = (out / "docs/process/risk-tiers.md").read_text()
    vi = (out / "docs/process/verification-independence.md").read_text()
    for doc in (tiers, vi, review):
        assert "refute.md" in doc
        assert "one run at Tier 2" not in doc and "From Tier 2 on, and for the gates" not in doc
    assert "`refute.md` owns that table" in tiers and "`refute.md` owns the table" in vi
    # Tier 3's second opinion reads the same in both docs
    assert "(where configured) second-opinion review" in tiers
    assert "where configured, a second-opinion review" in vi


def test_execute_names_its_duties_before_pushed_and_testing_owns_the_own_conditions_rule(render_ro):
    out = render_ro( {"project_name": "demo"})
    execute = (out / ".claude/commands/execute.md").read_text()
    duties = execute.split("**Before you report `pushed`:**", 1)[1].split("\n\n", 1)[0]
    for duty in ("A contradiction is a question, not a note", "matches its planned inventory",
                 "runs once under its own conditions", "After a blocking review round"):
        assert duty in duties, duty
    assert "ROOT-CAUSE work=<id> round=<r>: <cause> — sites: <sites> — <tests>" in duties
    assert "attest.py --dry-run" in duties
    # a planned transition table is checked row class by row class — missing forbidden
    # transitions were a downstream blocker cluster; no general self-refute step is added
    item2 = duties.split("matches its planned inventory", 1)[1].split("\n3. ", 1)[0]
    assert "every row class has a test and every forbidden transition a negative test" in item2
    # a fix covers its failure class, not the reported line — what the delta round judges
    assert "covers the failure class everywhere it can recur" in item2 and "What each round judges" in item2
    assert "decision partner" in execute
    testing = (out / "docs/process/testing.md").read_text()
    assert "## Test under the conditions the change creates" in testing
    catalog = (out / "docs/process/failure-catalog.md").read_text()
    assert "Test under the conditions the change creates" in catalog  # the catalog points to the one home
    tower = (out / "docs/process/tower.md").read_text()
    assert "question-unrouted" in tower and "decision_channel" in tower


def test_round_economy_shows_an_exception_and_merge_residue_names_stacked_prs(render_ro):
    out = render_ro( {"project_name": "demo"})
    review = (out / ".claude/commands/review.md").read_text()
    economy = review.split("Round economy", 1)[1]
    assert ('--exception "second lens attested after the fix landed"' in economy
            and "REVIEW-EXCEPTION work=42 round=2:" in economy)
    commits = (out / "docs/process/commits.md").read_text()
    merge = commits.split("**Merge leaves no residue.**", 1)[1].split("\n\n", 1)[0]
    assert "Retarget a PR stacked on the branch before deleting it" in merge


def test_execute_exercises_named_host_preconditions_before_review(render_ro):
    """Review rounds failed on credentials and fixtures nobody ran first; extended, no new duty item."""
    out = render_ro( {"project_name": "demo"})
    execute = (out / ".claude/commands/execute.md").read_text()
    duties = execute.split("**Before you report `pushed`:**", 1)[1].split("\n\n", 1)[0]
    item3 = duties.split("\n3. ", 1)[1].split("\n4. ", 1)[0]
    assert "a host capability, a credential or an integration fixture the plan names" in item3
    assert "exercised on this host before the review" in item3
    assert "is a `DECISION NEEDED` (item 1), not a note" in item3
    assert "\n5. " not in duties


def test_execute_reads_the_owner_and_callers_not_only_the_task_files(render_ro):
    # the absolute "load only tasks.md plus the files that task names" hid the
    # existing owner (mandatory rule 4) — replaced by a targeted owner/caller
    # search that still forbids a full repository read and recursive specs/
    out = render_ro( {"project_name": "demo"})
    execute = (out / ".claude/commands/execute.md").read_text()
    workflow = (out / "docs/process/workflow.md").read_text()
    assert "load only `tasks.md` plus the files that task names" not in execute
    for text in (execute, workflow):
        flat = " ".join(text.split())
        assert "Start with the task's files." in flat
        assert ("Before adding or changing a rule, parser or helper, inspect the existing "
                "owner and its relevant callers and tests") in flat
        assert "not a full repository read" in flat
        assert "Follow only relevant references" in flat or "follow only relevant references" in flat
        assert "Update the task's affected-file list when necessary" in flat
        assert "Do not load `specs/` recursively." in flat


def test_rename_remove_move_inventory_lives_in_plan_and_execute_only_compares(render_ro):
    # the inventory moved from execute's "before pushed" into planning: the
    # affected duties are captured before code (worked move example) and
    # execute only compares the diff against them — no second inventory
    for speckit in (True, False):
        out = render_ro( {"project_name": "demo", "modules": {"speckit": speckit}})
        plan = (out / ".claude/commands/plan.md").read_text()
        assert "A rename, removal or move is inventoried here, before any code" in plan
        for sink in ("callers", "rules", "IDs", "baselines", "docs", "registries"):
            assert sink in plan, sink
        assert "existing task" in plan and "the tasks stay the one inventory" in plan
        # #223: the search for readers and writers is evidence in `## Consumers`, the changes stay in tasks
        assert "`## Consumers`: per changed item the command and its\nhits (`path:line`), nothing else" in plan
        # the moved rule's duties stay recognisable at their new owner
        assert "duty: marker in plan blocks → gate B, pinned" in plan
        execute = (out / ".claude/commands/execute.md").read_text()
        assert "enumerated by sink" not in execute
        assert "compare only the actual diff against those planned changes" in execute
        assert "moved duty is still fulfilled at its named new owner" in execute
        assert "No second full inventory" in execute
        workflow = (out / "docs/process/workflow.md").read_text()
        assert "A rename, removal or move is inventoried here, before code" in workflow


def test_a_block_is_verified_before_it_counts(render_ro):
    """v2.56: a third of downstream reviews blocked, some on paperwork; a block
    names its failure scenario and survives an independent scored check."""
    out = render_ro( {"project_name": "demo", "harnesses": {"claude": True}})
    vi = " ".join((out / "docs/process/verification-independence.md").read_text().split())
    assert "A block is verified before it counts" in vi and "Below 80" in vi
    assert "never runs through the change is pre-existing" in vi
    review = " ".join((out / ".claude/commands/review.md").read_text().split())
    assert "Verify every block before you attest it." in review
    assert "Merge danger" in review and "at most ~400 words" in review
    bundle = (out / "scripts/process/make_review_bundle.py").read_text()
    assert "names its failure scenario" in bundle and "below 80 of 100" in bundle


def test_review_checklist_walks_silent_failures(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/review-checklist.md").read_text()
    assert "## Silent failures" in text
    for probe in ("Catch blocks", "Fail open vs. closed", "Cleanup on the error path"):
        assert probe in text, probe


def test_debug_and_brainstorm_methods_have_one_owner(render_ro):
    out = render_ro( {"project_name": "demo", "harnesses": {"claude": True}})
    workflow = " ".join((out / "docs/process/workflow.md").read_text().split())
    assert "A loop that goes red on this bug, before any theory." in workflow
    assert "ask them in rounds, not one at a time" in workflow
    debug = (out / ".claude/commands/debug.md").read_text()
    assert "follow the method in `docs/process/workflow.md` (Debug)" in debug
    assert "Three to five" not in debug  # the method lives in workflow.md only


def test_testing_names_tests_that_prove_nothing(render_ro):
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/testing.md").read_text()
    assert "**Tautological:**" in text and "Mock only at the system's boundary" in text


def test_testing_pins_the_lane_contract(render_ro):
    # #184 → #206: the four project rules are shipped code now; the doc names
    # each piece and keeps what the data must get right
    out = render_ro( {"project_name": "demo"})
    text = (out / "docs/process/testing.md").read_text()
    for piece in ("**One test path", "`docs/process/testing.local.json`", "`scripts/process/test_select.py",
                  "`scripts/process/pre_push.py`", "`scripts/process/lane.py`",
                  "`scripts/process/certificate.py`", "**closest test package**", "**parallel, bounded**",
                  "**measure**", "holds one lane once"):
        assert piece in text, piece
    for script in ("test_select.py", "pre_push.py", "lane.py", "certificate.py", "testing_config.py"):
        assert (out / "scripts/process" / script).is_file(), script


def test_the_tier_is_rechecked_and_value_changes_are_inventoried(render_ro):
    # downstream: an under-tiered plan rewrote the only SSRF guard; an image tag
    # pinned in Makefile, tests and docs changed without a search for its readers
    out = render_ro( {"project_name": "demo", "modules": {}, "harnesses": {"claude": True}})
    checklist = (out / "docs/process/review-checklist.md").read_text()
    assert "## Does the declared tier hold?" in checklist and "only place a boundary is" in checklist
    assert "run the search for the\n  old value yourself" in checklist
    plan = (out / ".claude/commands/plan.md").read_text()
    assert "a version, path or constant" in plan and "The tier carries its reason" in plan
    # #223: defaults, timeouts, formats, layouts, env vars and process assumptions count too
    for item in ("a default or timeout", "a file format or ledger line", "an environment variable",
                 "which process something runs in"):
        assert item in plan, item
    assert "0. TIER" in (out / "docs/process/refute.md").read_text()


def test_the_kenni_backport_lessons_are_pinned(render_ro):
    # v2.72 (#221, #226, #235): what a downstream project learned stays in the docs
    out = render_ro( {"project_name": "demo", "harnesses": {"claude": True}})
    docs = out / "docs/process"
    testing = (docs / "testing.md").read_text()
    for piece in ("Test lanes are a shared resource", "**Stages", "(`addopts`)", "PYTEST_XDIST_WORKER",
                  "75 a lane stayed busy", "**The net under a selection.**", "`OnFailure=`"):
        assert piece in testing, piece  # the net under merge_scope: #232 AC-4
    assert "Test lanes are a shared resource" in (out / "scripts/process/lane.py").read_text()
    assert "neither route carries a hosted job" in (docs / "commits.md").read_text()
    assert "flock -n" in (docs / "improvement-weekly.md").read_text()
    assert "the inbox file with `merge=union`" in (docs / "journal-state-plans.md").read_text()
    commands = out / ".claude/commands"
    assert "carries its anchors" in (commands / "plan.md").read_text()
    assert "carries its anchors" in (docs / "workflow.md").read_text()
    assert "Spend turns on edits, not on finding" in (commands / "execute.md").read_text()
    assert "observable sentence" in (commands / "quick.md").read_text()
    assert "--commit --with" in (commands / "review.md").read_text()


def test_the_gates_workflow_cancels_superseded_runs_never_on_main(render_ro):
    import yaml
    out = render_ro( {"project_name": "demo"})
    wf = yaml.safe_load((out / ".github/workflows/process-gates.yml").read_text())
    assert wf["concurrency"] == {"group": "${{ github.workflow }}-${{ github.ref }}",
                                 "cancel-in-progress": "${{ github.ref != 'refs/heads/main' }}"}


def test_each_packet_says_who_executes_it(render_ro):
    # Kenni backport II (E2): the plan decides delegate | retain-context per packet,
    # /execute follows it and reports the mode; the tower keeps handoff apart from the model
    out = render_ro( {"project_name": "demo", "harnesses": {"claude": True}})
    commands = out / ".claude/commands"
    assert "`Execution: delegate | retain-context`" in (commands / "plan.md").read_text()
    execute = (commands / "execute.md").read_text()
    assert "Decide handoff versus retaining context per coherent packet" in execute
    assert "it never commits" in execute and "--execution delegate|retain-context" in execute
    assert "Offload reading, never the change" not in execute
    # #246: what every handoff carries and returns, and what a larger model needs
    flat = " ".join(execute.split())
    for part in ("a single one as much as a parallel one", "the paths it must not touch",
                 "the narrow command that proves them", "red before its change and green after it",
                 "neither the parent plan's tier nor an infrastructure failure is one"):
        assert part in flat, part
    prompt = " ".join(render_ro( {"project_name": "demo", "harnesses": {"copilot": True}})
                      .joinpath(".github/prompts/execute.prompt.md").read_text().split())
    assert "the paths it must not touch" in prompt and "red before and green after" in prompt
    assert "infrastructure failure is one" in " ".join((out / "docs/process/tower.md").read_text().split())
    assert "**Handoff is separate from model selection.**" in (out / "docs/process/tower.md").read_text()
    assert "Execution: delegate | retain-context" in (out / "docs/process/workflow.md").read_text()


def test_codex_workers_name_their_prerequisite_and_the_way_out(render_ro):
    # Kenni backport II (E1, owner 2026-10-15): an installed, logged-in Codex CLI on the
    # host is a prerequisite; a Codex review attests through handoff; without Codex the
    # recorded way out holds
    out = render_ro( {"project_name": "demo"})
    tower = (out / "docs/process/tower.md").read_text()
    assert "**Codex workers (`--harness codex`).** Prerequisite: an installed, logged-in" in tower
    assert "`dispatch.py handoff <branch>`" in tower and "**Without Codex.**" in tower
    assert "codex unavailable <row-id>" in tower
    independence = (out / "docs/process/verification-independence.md").read_text()
    assert "attests end to end" in independence and "Codex as a tool inside a Claude review" not in independence
    assert (out / "docs/process/model-policy.codex.json").is_file()
    assert (out / "scripts/process/_dispatch_codex.py").is_file()


def test_the_bundle_example_runs_claude_without_tools_from_stdin():
    """#254: the `bundle` token claims the reviewer saw only the bundle — the documented
    call must turn the tools off and read the bundle from stdin, never as argv."""
    from pathlib import Path
    text = (Path(__file__).resolve().parents[1] / "template/docs/process/verification-independence.md"
            ).read_text(encoding="utf-8")
    line = next(ln for ln in text.splitlines() if ln.startswith("- **Claude Code:**"))
    assert '--tools ""' in line and "< /tmp/bundle.md" in line, line
    assert '"$(cat' not in line, line


# --- v2.77 F: plan quality and review-fix rounds (#293, #297) ---------------------------

def _flat(path) -> str:
    return " ".join(path.read_text().split())


def test_the_plan_brief_attacks_the_state_space_and_calibrates_severity(render_ro):
    """#293: 39 % of the blocking findings downstream were plan gaps — states, windows and
    an open grammar handled by enumeration that the plan review never asked about."""
    out = render_ro( {"project_name": "demo"})
    refute = (out / "docs/process/refute.md").read_text()
    brief = " ".join(refute.split("## Refuting a plan", 1)[1].split("\n## ", 1)[0].split())
    step = brief.split("STATE SPACE", 1)[1].split("Report each finding", 1)[0]
    for asked in ("states and windows", "open grammar", "unmeasured premise", "stale against the base"):
        assert asked in step, asked
    assert brief.index("6. EXECUTABLE") < brief.index("7. STATE SPACE") < brief.index("8. the BYPASSES")
    assert "A failure class the plan leaves undecided is at least `major`" in brief


FIX_ROUND = ("sites: none — <reason>", "differential test", "300 production lines or six findings",
             "REPLAN work=<id> round=<r>: increment|rebuild — <reason>", "new plan review")


def test_fixing_a_review_round_is_one_paragraph_in_every_execute_entry(render_ro):
    """#297 AC-1/2/3: a fix names its sibling sites and a class test, a shared function gets a
    differential test, a large pass goes in steps by failure class, a second block replans."""
    out = render_ro( {"project_name": "demo"})
    workflow = _flat(out / "docs/process/workflow.md")
    execute = _flat(out / ".claude/commands/execute.md")
    for text in (workflow, execute):
        para = text.split("**Fixing a review round.**", 1)[1][:1500]
        for phrase in FIX_ROUND + ("ROOT-CAUSE work=<id> round=<r>: <cause> — sites: <sites> — <tests>",
                                   "red_evidence.py --cause"):
            assert phrase in para, phrase
    duties = execute.split("**Before you report `pushed`:**", 1)[1]
    assert "ROOT-CAUSE work=<id> round=<r>: <cause> — sites: <sites> — <tests>" in duties
    sys.path.insert(0, str(out / "scripts/process"))
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("dispatch_v277", out / "scripts/process/dispatch.py")
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
        prompt = mod.prompt_for("execute", 7, 2, "7-work", "m")
    finally:
        sys.path.remove(str(out / "scripts/process"))
    assert "Fixing a review round" in prompt
    for phrase in FIX_ROUND:
        assert phrase in prompt, phrase


def test_rule_4_names_replan_from_the_second_block_and_a_plan_review_after_a_rebuild(render_ro):
    out = render_ro( {"project_name": "demo"})
    line = "REPLAN work=<id> round=<r>: increment|rebuild — <reason>"
    rules = _flat(out / "docs/process/mandatory-rules.md")
    assert line in rules and "second blocked review round of a work" in rules
    assert "a `rebuild` sends the plan through a new plan review" in rules
    vi = _flat(out / "docs/process/verification-independence.md")
    blocks = vi.split("**What blocks, and when the rounds stop.**", 1)[1]
    assert line in blocks and "new plan review" in blocks
    for rel in ("docs/process/review-checklist.md", "docs/process/tower.md", ".claude/commands/review.md"):
        text = _flat(out / rel)
        assert "REPLAN" in text and "rebuild" in text and "plan review" in text, rel


def test_the_review_section_caps_the_loop_with_the_replan_of_execute(render_ro):
    """Refute v2.77 F: the Review section named the old trigger ("the second block on one
    element") beside Execute's REPLAN from the work's second blocked round."""
    out = render_ro( {"project_name": "demo"})
    workflow = _flat(out / "docs/process/workflow.md")
    review = workflow.split("## Review", 1)[1].split("\n## ", 1)[0]
    assert "second block on one element" not in review
    assert ("from the second blocked round of the work the fix session first records "
            "`REPLAN work=<id> round=<r>: increment|rebuild — <reason>` in the plan") in review


def test_the_record_lists_that_ride_the_attestation_name_replan(render_ro):
    """Refute v2.77 F: `check_review.records_only` takes a REPLAN line as a record, so the
    lists of what may ride the attestation name it too."""
    out = render_ro( {"project_name": "demo"})
    vi = _flat(out / "docs/process/verification-independence.md")
    assert "REFUTE, ROOT-CAUSE, REPLAN, REVIEW and dated DECISION lines" in vi
    assert "plan lines (REFUTE, ROOT-CAUSE, REPLAN, DECISION, skips)" in vi


def test_the_fix_pass_rate_is_stated_as_measured(render_ro):
    """Refute v2.77 F: downstream, fix passes above 300 production lines drew a fix-induced
    blocker in 67–100 % of next rounds (n=13), six to nine findings in 46 %, ten or more in
    86 % — not "about half" tied to the 300 lines."""
    out = render_ro( {"project_name": "demo"})
    rate = "in two of three next rounds or more"
    workflow = _flat(out / "docs/process/workflow.md")
    para = workflow.split("**Fixing a review round.**", 1)[1].split("## Review", 1)[0]
    assert rate in para and "six to nine findings in about half, ten or more in most" in para
    review = _flat(out / ".claude/commands/review.md")
    assert rate in review.split("`FIX-PASS WARNING`", 1)[1][:400]
    for text in (workflow, review):
        assert "about half the rounds" not in text


def test_a_measured_regression_scores_100_and_gate_deltas_get_a_reviewer_with_tools(render_ro):
    """#297 AC-4: a measured old/new difference is evidence, not a claim to score down."""
    out = render_ro( {"project_name": "demo"})
    sentence = ("A measured old/new difference scores 100: the scorer may refute the measurement, "
                "never lower the score.")
    vi = _flat(out / "docs/process/verification-independence.md")
    assert sentence in vi.split("**What blocks, and when the rounds stop.**", 1)[1]
    bundle = re.sub(r'"\s*\n\s*"', "", (out / "scripts/process/make_review_bundle.py").read_text())
    assert sentence in " ".join(bundle.split())
    tools = "A delta round over gate or security code needs a reviewer with tools"
    assert tools in vi and tools in _flat(out / ".claude/commands/review.md")


TALLY = ("A wrong number or list in the plan that the work acts on (the count a test will check, "
         "the files a task changes) is `minor` with `action=fix` — never blocking, unless it hides "
         "an undecided behaviour.")


def test_a_tally_the_work_acts_on_is_minor_in_every_carrier(render_ro):
    """#329: plan rounds blocked on counting errors. "What blocks" owns the rule, `/review` and
    the bundle preamble carry it word for word; a tally nothing acts on stays a `nit` — one
    class, one severity."""
    out = render_ro( {"project_name": "demo"})
    vi = _flat(out / "docs/process/verification-independence.md")
    blocks = vi.split("**What blocks, and when the rounds stop.**", 1)[1].split("**A block is verified", 1)[0]
    review = _flat(out / ".claude/commands/review.md")
    bundle = " ".join(re.sub(r'"\s*\n\s*"', "", (out / "scripts/process/make_review_bundle.py").read_text()).split())
    block_rule = bundle.split("BLOCK_RULE = (", 1)[1].split("DELTA_ROUND_RULE", 1)[0]
    for name, text in (("verification-independence", blocks), ("review", review), ("BLOCK_RULE", block_rule)):
        assert TALLY in text, name
        assert "a tally nothing acts on" in text, name
    assert "a tally or the PR text" not in vi and "a tally or the PR text" not in block_rule
    assert "tallies are nits" not in review
    refute = _flat(out / "docs/process/refute.md")
    brief = refute.split("## Refuting a plan", 1)[1].split("## What happens with the findings", 1)[0]
    undecided = ("A failure class the plan leaves undecided is at least `major`: the code review finds it "
                 "again, at the price of an execute round.")
    assert undecided in brief
    after = brief.split(undecided, 1)[1]
    assert "a wrong count or list in the plan" in after and '"What blocks"' in after
    checklist = (out / "docs/process/review-checklist.md").read_text()
    completeness = " ".join(checklist.split("## Completeness", 1)[1].split("\n## ", 1)[0].split())
    assert "a wrong count or list in the plan" in completeness
    for text in (refute, completeness):
        assert "`minor` with `action=fix`" not in text  # a reference, no second wording


def test_the_catalog_names_a_decision_after_an_await_on_a_stale_snapshot(render_ro):
    """#293 AC-3: windows and races were the largest group of fix-induced blockers (15)."""
    out = render_ro( {"project_name": "demo"})
    catalog = (out / "docs/process/failure-catalog.md").read_text()
    facts = catalog.split("## Facts and state", 1)[1].split("\n## ", 1)[0]
    entry = facts.split("**Decision after an await on a stale snapshot:**", 1)[1].split("\n- **", 1)[0]
    flat = " ".join(entry.split())
    assert "*Test:*" in flat and "run the other path inside the window" in flat
    for stack in ("Python:", "React:", "Swift:"):
        assert stack in flat, stack
    assert "to_thread" in flat and "stale closure" in flat and "reentran" in flat


def test_the_monthly_review_reads_the_baseline_before_tidy(render_ro):
    """tidy deletes older reports of closed works and compact_journal drops skip lines —
    the baseline runs first and its numbers go into the report."""
    out = render_ro( {"project_name": "demo"})
    monthly = _flat(out / "docs/process/improvement-monthly.md")
    assert "process_kpis.py baseline" in monthly
    assert monthly.index("process_kpis.py baseline") < monthly.index("tidy.py --apply")
    assert "- Baseline:" in (out / "docs/process/improvement-monthly.md").read_text()


# --- v2.80 R: relief rules in the docs, advice only, no gate --------------------------

def test_the_plan_advises_a_cut_by_size_and_at_the_stack_boundary(render_ro):
    """R1/R2: downstream, works above 1,500 product lines needed three or more rounds in
    53 % (under 200: 10 %), work across stacks in 44 % (one stack: 18 %) — the plan checks
    the cut as advice; `size` measures whether it pays, where telemetry ships."""
    full = render_ro( {"project_name": "demo",
                                      "modules": {"speckit": True, "telemetry": True}})
    bare = render_ro( {"project_name": "demo", "modules": {}})
    for out in (full, bare):
        plan = _flat(out / ".claude/commands/plan.md")
        assert "split along contracts into stacked plans (*phase-of*)" in plan
        assert ("a plan that expects clearly more than about 500 product lines checks, before "
                "its plan review, a split into stacked plans") in plan
        assert "advice, not a field" in plan
        assert "plan review, review, attestation, merge" in plan
        assert "first the contract as its own work, then each side" in plan
        review = _flat(out / ".claude/commands/review.md")
        assert '(`/plan`, "Cut by size and at the stack boundary")' in review
    assert "`process_kpis.py size`" in _flat(full / ".claude/commands/plan.md")
    assert "size`" not in _flat(bare / ".claude/commands/plan.md")  # no telemetry, no report


def test_a_plan_cites_the_facts_it_builds_on_and_peer_statements_stay_assumptions(render_ro):
    """#351: downstream, a plan was written before the contract was read and took a peer
    session's message as fact — three endpoints it planned were already in the contract.
    Rule 1 covered sub-agent summaries only, and `/plan` asked evidence of consumers only."""
    out = render_ro( {"project_name": "demo"})
    rules = _flat(out / "docs/process/mandatory-rules.md")
    assert ("A statement from another agent session — a peer message, an agent-written issue "
            "comment, a hand-over — is `[assumption]` too, until checked against the artifact") in rules
    plan = _flat(out / ".claude/commands/plan.md")
    assert "**Facts the plan builds on carry their source** (`docs/process/workflow.md`" in plan
    assert "names the contract place it read" in plan
    checklist = _flat(out / "docs/process/review-checklist.md")
    assert ("a fact about existing code or a contract that the plan builds on, with neither a "
            "source nor an `[assumption]` tag, is a finding") in checklist
    # v2.81 (plan review of v2.80.1): one severity rule for both cases, no escape through the
    # tag, no bookkeeping block (#329), and the duty in workflow.md for every harness
    assert ("blocking when a decision, task or acceptance criterion rests on it and the code or "
            "contract contradicts it; otherwise a minor finding") in checklist
    assert "an unverified fact that holds is never a block" in checklist
    assert '(`workflow.md`, Plan, "Facts the plan builds on")' in checklist
    bare = render_ro( {"project_name": "demo", "harnesses": {"claude": False, "copilot": True}})
    for out_ in (out, bare):
        workflow = _flat(out_ / "docs/process/workflow.md")
        assert "**Facts the plan builds on carry their source.**" in workflow
        assert "check it at an actual consumer while planning" in workflow
        assert "put a locally reversible check first in Execute" in workflow
        assert "bounded, throwaway [spike](#spike) if feasibility or the contract is still open" in workflow
        assert "The executor writes and runs the new red/green test." in workflow


def test_an_open_approach_is_a_spike_first_in_plan_and_brainstorm(render_ro):
    """R5: churn on files that no longer exist was a quarter of the product churn downstream —
    the spike path existed (workflow.md) but nothing pointed to it when the approach was open."""
    full = render_ro( {"project_name": "demo",
                                      "modules": {"speckit": True, "telemetry": True}})
    bare = render_ro( {"project_name": "demo", "modules": {}})
    for out in (full, bare):
        assert "Spike code is throwaway" in _flat(out / "docs/process/workflow.md")
        for command in ("plan.md", "brainstorm.md"):
            text = _flat(out / ".claude/commands" / command)
            assert 'a spike first (`docs/process/workflow.md`, "Spike")' in text, command
            assert "no review, no merge" in text, command


def test_the_rule_budget_asks_for_yield_and_eight_covered_weeks(render_ro):
    """R4: every rule costs in every work; removal is argued from eight covered, triaged
    weeks of events — a thin log answers "unknown", never "candidate"."""
    from pathlib import Path
    out = render_ro( {"project_name": "demo"})
    opt = _flat(out / "docs/process/optimization.md")
    budget = opt.split("**The rule budget.**", 1)[1].split(" - **", 1)[0]
    for phrase in ("Every rule costs in every work", "names its expected yield",
                   "never blocked alone and found no confirmed defect",
                   "covers those eight weeks", 'the answer is "unknown", not "candidate"'):
        assert phrase in budget, phrase
    monthly = _flat(out / "docs/process/improvement-monthly.md")
    assert '(`optimization.md`, "The rule budget")' in monthly
    assert '"unknown"' in monthly
    maintaining = " ".join((Path(__file__).resolve().parents[1] / "MAINTAINING.md").read_text().split())
    rule = maintaining.split("**Vereinfachen.**", 1)[1].split(" - **", 1)[0]
    for phrase in ("Jede Regel kostet in jeder Arbeit", "erwarteten Ertrag", "acht Wochen",
                   "sonst ist die Antwort „unbekannt“, nicht „Kandidat“"):
        assert phrase in rule, phrase


def test_the_plan_runs_the_gates_before_its_review_bundle(render_ro):
    """v2.94 C3: the plan-review bundle runs no preflight; the gates run after the plan
    commit and before the bundle, so a red plan-structure costs no second plan round."""
    out = render_ro( {"project_name": "demo", "harnesses": {"claude": True, "copilot": True}})
    plan = _flat(out / ".claude/commands/plan.md")
    review = plan.split("**A plan is reviewed before `planned` (Tier 2+).**", 1)[1]
    assert review.index("gate_runner.py") < review.index("make_review_bundle.py --plan"), review[:400]
    prompt = _flat(out / ".github/prompts/plan.prompt.md")
    assert prompt.index("gate_runner.py") < prompt.index("on its bundle"), prompt


def test_maintaining_carries_the_freeze_until_december():
    """v2.94 A3, owner 2026-11-10 (PR #407): no new rules, gates or mandatory lines until
    2026-12-08 — only fixes that unblock work, removed effort and tool-written measurements."""
    from pathlib import Path
    maintaining = " ".join((Path(__file__).resolve().parents[1] / "MAINTAINING.md").read_text().split())
    limits = maintaining.split("## Grenzen", 1)[1].split("## ", 1)[0]
    assert "**Einfrieren bis 2026-12-08.**" in limits
    assert "keine neuen Regeln, Gates oder Pflichtzeilen im Template" in limits
    for phrase in ("Korrekturen, die Arbeit blockieren", "Änderungen, die Aufwand entfernen",
                   "Messwerte, die Werkzeuge schreiben, ohne neue Zeile für Agenten",
                   "Owner-Entscheidung vom 2026-11-10", "PR #407"):
        assert phrase in limits, phrase


def test_every_template_change_is_reviewed_with_a_regression_lens():
    from pathlib import Path
    """Owner, 2026-10-31: a change to the process template must not open an old hole while it
    closes a new one. v2.80.1 (one paragraph of rule text) went out without plan review or
    review — size was read as an exemption, and no step asked which earlier fix a change
    weakens."""
    maintaining = " ".join((Path(__file__).resolve().parents[1] / "MAINTAINING.md").read_text().split())
    assert "Die Größe einer Änderung ist keine Ausnahme" in maintaining
    assert "**Regressions-Linse.**" in maintaining
    assert "welche frühere Lücke sie wieder öffnet" in maintaining
    assert "auch reiner Regeltext" in maintaining
    # v2.81: the refute sentence stays, scoped to the template's own rule text (refute.md
    # governs project work), so the two no longer read as a contradiction
    assert "für den Regeltext dieses Templates, zusätzlich zu `template/docs/process/refute.md`" in maintaining


# --- v2.99 G6/G7: a pre-existing finding below the threshold; the steward's start (#421, #420)

def test_refute_owns_when_a_pre_existing_finding_becomes_an_issue(render_ro):
    """#421: "every pre-existing finding is an issue" filed defects nobody would hit.
    refute.md owns the threshold; below it the finding is a named residual in the REFUTE
    line's summary, and the two places that repeated the old rule point here."""
    out = render_ro( {"project_name": "demo", "modules": {"github_issues": True}})
    findings = " ".join((out / "docs/process/refute.md").read_text()
                        .split("## What happens with the findings", 1)[1].split("\n## ", 1)[0].split())
    assert ("A PRE-EXISTING finding becomes an issue when it (a) breaks an acceptance criterion "
            "or the Definition of Done of merged work, (b) is a correctness or security defect "
            "on main, or (c) the owner wants it as an issue, by a `DECISION` line.") in findings
    assert "Otherwise it is a named residual" in findings
    assert "`residual <label>: <reason>`" in findings  # in the REFUTE line's summary
    assert "`FINDING … action=accept`" in findings and "`action=follow-up`" in findings
    assert "A PRE-EXISTING finding becomes an issue; it is not" not in findings  # the old rule
    # the tool that writes the line names the residual as a summary's content
    assert "residual <label>: <reason>" in (out / "scripts/process/refute_line.py").read_text()
    # the repeats point to the owner instead of restating "an issue"
    vi = _flat(out / "docs/process/verification-independence.md")
    after = vi.split("never runs through the change is pre-existing", 1)[1][:200]
    assert "refute.md" in after and "an issue rather than this work's block" not in vi
    bundle = out / "scripts/process/make_review_bundle.py"
    sys.path.insert(0, str(bundle.parent))
    try:
        import importlib.util
        spec = importlib.util.spec_from_file_location("mrb_g6", bundle)
        mod = importlib.util.module_from_spec(spec)
        spec.loader.exec_module(mod)
    finally:
        sys.path.pop(0)
    rule = mod.BLOCK_RULE.split("never runs through the change is pre-existing", 1)[1][:200]
    assert "refute.md" in rule and "an issue, not a block" not in mod.BLOCK_RULE


_START = re.compile(r"`([^`]*dispatch\.py start --issue[^`]*)`")


def test_every_start_example_names_the_track(render_ro):
    """#420: with `steering.tracks` set, a first start without `--track` is refused, and the
    steward's one runnable example had none. Every `dispatch.py start --issue` in the template's
    commands and docs names it — a synopsis (`--phase a|b`) lists `[--track <name>]`, an example
    names `--track`, and an optional one says when it is required. Wrapped lines are joined."""
    out = render_ro( {"project_name": "demo",
                            "harnesses": {"claude": True, "copilot": True, "agents_md": True}})
    docs = [p for p in out.rglob("*.md")
            if p.relative_to(out).parts[0] in ("docs", ".claude", ".github") or p.name == "AGENTS.md"]
    seen = {"synopsis": 0, "example": 0}
    for path in docs:
        text = " ".join(path.read_text().split())
        for m in _START.finditer(text):
            span, rel = m.group(1), path.relative_to(out).as_posix()
            phase = span.split("--phase", 1)[1].split()[0] if "--phase" in span else ""
            if "|" in phase:
                seen["synopsis"] += 1
                assert "[--track <name>]" in span, (rel, span)
            else:
                seen["example"] += 1
                assert "--track" in span, (rel, span)
            if "[--track" in span:  # optional: the text right after says when it is required
                assert "steering.tracks" in text[m.end():m.end() + 160], (rel, span)
    assert seen["synopsis"] >= 1 and seen["example"] >= 1, seen  # tower.md's synopsis, the steward's example


# --- v2.100 H1: hardening behind an intact guard stays at Tier 2 (#434) ------------------

_TIER_TABLE = (
    "| **Tier 2** | Changes behavior that another component, tool, or persisted state **depends on**: "
    "an interface/contract, a schema, a cross-component effect | Plan → execute → review before merge |",
    "| **Tier 3** | Auth, persistence/migrations, security surface, or multi-repo contract | "
    "Plan + upfront design + review + (where configured) second-opinion review |",
)
_TIER_QUESTIONS = (
    "- Does it **read or write persistence** (a database, a file, a durable store)?",
    "- Does **untrusted or user-controlled input leave the process** — a redirect, rendered markup, "
    "a query, a subprocess, a file path?",
    "- Does it touch **auth**, an **interface/contract** other code depends on, or **more than one surface**?",
    "- Could it **lose or corrupt data**, or is it a **repeated change to the same owner** "
    "(see mandatory rule 4)?",
    "A yes to any of these lifts the change to **Tier 2+ regardless of diff size**",
    "**Floor, not ceiling:** a label or convention may raise a tier; it never lowers the derived tier. "
    "Below the derived tier only with a one-line written justification.",
)


def test_the_hardening_exception_is_one_paragraph_with_its_limits(render_ro):
    """#434: a consolidation behind intact guards sat two days at Tier 3 downstream. One
    exception lets it be Tier 2 — security surface only, three conditions, the exclusions
    (the only enforcement point, gate code) and a floor at Tier 2; nothing else moves."""
    out = render_ro( {"project_name": "demo"})
    raw = (out / "docs/process/risk-tiers.md").read_text()
    for kept in _TIER_TABLE + _TIER_QUESTIONS:  # table and the four questions unchanged
        assert kept in raw, kept
    paras = [p for p in raw.split("\n\n") if p.startswith("**Hardening behind an intact guard.**")]
    assert len(paras) == 1, "exactly one paragraph"
    assert (raw.index("A yes to any of these lifts") < raw.index(paras[0])
            < raw.index("**Verification scales too.**"))
    para = " ".join(paras[0].split())
    for phrase in (
        "only when Tier 3 follows from the security surface alone",
        "also touches auth, persistence/migrations or a contract across repository boundaries stays Tier 3",
        # (1) the consumer search, a guard per path
        "runs the consumer search over the changed place", "for each path, the guard that stays in force",
        "the only check for even one path, the change is Tier 3",
        # (2) two tests
        "a unit test of the hardened check alone that is red against the previous version",
        "the surviving guard blocks the attack without the hardening, on each path the consumer search names",
        # (3) at the owner
        "lands at the boundary's owner, not as an added wrapper", "the decision of mandatory rule 4",
        # the exclusions
        "any change at a boundary's only enforcement point, a tightening included",
        "what reaches the only content check (its enumeration, resolution or decoding)",
        "a loosened or removed security control, one of two included and a parameter included",
        "any change to gate code or its configuration (`scripts/process/`)",
        "template updates that migrate enforcement",
        # the floor
        "never goes below Tier 2, not even with the one-line written justification",
        "the only way below Tier 3", "never lowers a tier that a label or the owner set",
    ):
        assert phrase in para, phrase
    # the two tier checks keep their wording and point to the paragraph
    checklist = _flat(out / "docs/process/review-checklist.md")
    assert ("When the changed code is the only place a boundary is enforced, the change is Tier 3, "
            "without exception. A hardening elsewhere, behind an intact guard, may be Tier 2: "
            "`risk-tiers.md`, \"Hardening behind an intact guard\".") in checklist
    refute = _flat(out / "docs/process/refute.md")
    assert ("the changed code as its only enforcement is Tier 3. That holds without exception; "
            "a hardening elsewhere, behind an intact guard, may be Tier 2: docs/process/risk-tiers.md, "
            "\"Hardening behind an intact guard\".") in refute


# --- v2.100 H2: four review rules — contract, terminal state, ideas, cause (#436) ---------

_FRAME = "\"The report frames the findings\""


def test_the_report_states_the_contract_and_keeps_process_ideas_apart(render_ro):
    """#436: a review judged findings without the promise they break, and applied its own
    process ideas after the verification. The checklist (bundled, so a dispatched reviewer
    reads it too) owns both rules — in its opening, which no section map leaves out."""
    out = render_ro( {"project_name": "demo",
                            "harnesses": {"claude": True, "copilot": True}})
    raw = (out / "docs/process/review-checklist.md").read_text()
    opening = " ".join(raw.split("\n## ", 1)[0].split())  # the part every bundle keeps
    para = opening.split("**The report frames the findings.**", 1)[1]
    assert "Right after its header block" in para and "to the first blank line" in para
    assert "states the feature contract in one sentence" in para
    assert "go under their own heading (`## Process ideas`) and are never applied in that review" in para
    assert "a diff applied there lands after the verification and is an unreviewed diff" in para
    assert not re.search(r"(?m)^## Process ideas", raw)  # no checklist section of that name
    for adapter in (".claude/commands/review.md", ".github/prompts/review.prompt.md"):
        text = _flat(out / adapter)
        assert f"`review-checklist.md`, {_FRAME}" in text, adapter
        assert "feature contract" in text and "process ideas" in text, adapter


def test_every_carried_field_reaches_a_named_terminal_state(render_ro):
    """#436: the terminal-state question had no vocabulary and no table, so a field that
    stopped half-way passed. The existing bullet keeps its scope and gains both."""
    out = render_ro( {"project_name": "demo"})
    completeness = _flat(out / "docs/process/review-checklist.md").split("## Completeness", 1)[1]
    bullet = completeness.split("Does every new field, value, or side-effect reach its **terminal state**", 1)[1]
    bullet = bullet.split(" - ", 1)[0]
    assert "`persisted | emitted | displayed | cached | ignored by design | future work`" in bullet
    assert "a value that is produced and never read is dead data" in bullet  # the wide scope stays
    assert "carried across persistence, an API or a worker" in bullet
    assert "`field → origin → terminal state → proof`" in bullet
    assert ("A field with no terminal state is a finding; it blocks once its failure scenario meets "
            "the threshold in `verification-independence.md` (\"What blocks\")") in bullet
    assert "deliberately dropped" not in bullet  # the old open list is gone


def test_follow_up_issues_are_grouped_by_cause_in_one_owner(render_ro):
    """#436: one issue per finding split one cause over several issues. refute.md owns the
    grouping; the github-issues module only points there."""
    out = render_ro( {"project_name": "demo", "modules": {"github_issues": True}})
    findings = " ".join((out / "docs/process/refute.md").read_text()
                        .split("## What happens with the findings", 1)[1].split("\n## ", 1)[0].split())
    assert "Follow-up issues are grouped by cause: one issue per cause, which it names once" in findings
    assert "not one issue per finding" in findings
    assert "(mandatory rule 4)" in findings and "separate proposal (#354)" in findings
    module = _flat(out / "docs/process/modules/github-issues.md")
    discovered = module.split("## Discovered work keeps the form and the trail", 1)[1]
    assert ("grouped by cause, one issue per cause — `refute.md` (\"What happens with the findings\") "
            "owns that rule") in discovered
    assert "not one issue per finding" not in module  # a pointer, not a copy


def test_p15_static_guard_closed_bypass_list_is_synced_across_docs_and_bundle(render_ro):
    """P1.5 (#449 AC-2, AC-3): static/structural guard closed bypass list and no hypothetical
    future-edit blockers stay synchronized across verification-independence.md, review-checklist.md,
    .claude/commands/review.md and make_review_bundle.py:BLOCK_RULE."""
    out = render_ro( {"project_name": "demo"})
    vi = _flat(out / "docs/process/verification-independence.md")
    checklist = _flat(out / "docs/process/review-checklist.md")
    review = _flat(out / ".claude/commands/review.md")
    bundle = " ".join(re.sub(r'"\s*\n\s*"', "", (out / "scripts/process/make_review_bundle.py").read_text()).split())
    block_rule = bundle.split("BLOCK_RULE = (", 1)[1].split("DELTA_ROUND_RULE", 1)[0]
    for name, text in (("verification-independence", vi), ("review-checklist", checklist),
                       ("review", review), ("BLOCK_RULE", block_rule)):
        assert "closed list" in text, name
        assert "a future writer could" in text, name
        assert "never a block" in text, name


def test_p25_model_policy_comments_stay_lean_and_review_model_docs_match_bundle(render_ro):
    """P2.5: model-policy*.json comments stay compact (>70% smaller than the 11.5 KB bloat)
    while keeping Claude Code transcript guidance, and REVIEW `model=` docs consistently
    ask for the concrete model id."""
    out = render_ro( {"project_name": "demo",
                            "harnesses": {"claude": True, "copilot": True}})
    mp = out / "docs/process/model-policy.json"
    mp_codex = out / "docs/process/model-policy.codex.json"
    assert len(mp.read_bytes()) < 3400, len(mp.read_bytes())
    assert len(mp_codex.read_bytes()) < 1600, len(mp_codex.read_bytes())
    for rel in (".claude/commands/review.md", ".github/prompts/review.prompt.md"):
        text = (out / rel).read_text()
        assert "--model <model-id>" in text and "--model <family>" not in text, rel
    for rel in ("docs/process/journal-state-plans.md", "docs/process/verification-independence.md"):
        text = (out / rel).read_text()
        assert "model=same" not in text, rel


def test_v2107_partner_steward_profile_and_autopilot_docs(render_ro):
    """v2.107: Partner-Steward profile preserves the non-implementing boundary while
    documenting ideation/draft subagents, exception watch with `failed`, autopilot,
    warm builds, fix cells, and REPLAN rebuild enforcement."""
    out = render_ro( {"project_name": "demo", "harnesses": {"claude": True}})
    steward = (out / ".claude/commands/steward.md").read_text()
    assert "## Partner & ideation" in steward
    assert "never implement product code" in " ".join(steward.split()).lower()
    assert "blocked,failed,stale,prompt,review-pass" in steward
    assert "dispatch.py autopilot" in steward
    assert "--phase build" in steward and "--brief" in steward and "--ref" in steward
    tower = (out / "docs/process/tower.md").read_text()
    assert "dispatch.py autopilot" in tower
    assert "tidy.apply_host()" in tower
    assert "--phase build" in tower and "fix" in tower and "REPLAN" in tower


def test_v2108_tower_ui_rendered_and_documented(render_ro):
    """v2.108: minimalist LAN tower_ui.py renders alongside tower.py and is documented in tower.md."""
    out = render_ro( {"project_name": "demo", "harnesses": {"claude": True}})
    ui_script = out / "scripts/process/tower_ui.py"
    assert ui_script.is_file()
    tower = (out / "docs/process/tower.md").read_text()
    assert "## Minimal LAN view (`tower_ui.py`)" in tower
    assert "dispatch.py queue move" in tower and "dispatch.py queue drop" in tower
    assert "TOWER_UI_TOKEN" in tower and "--read-only" in tower and "no TLS" in tower


def test_v2109_tier2_light_notation_track_refs_and_ui_hygiene_docs(render_ro):
    """v2.109: Tier-2-Light skip notation uses canonical `work=<id>-plan: tier-2-light`
    across risk-tiers.md, tower.md, and plan.md; tower.md documents `track_refs`;
    testing.md documents opt-in `ui-hygiene.local.json` and arming `ui-check`."""
    out = render_ro( {"project_name": "demo", "harnesses": {"claude": True}})
    rt = (out / "docs/process/risk-tiers.md").read_text()
    tower = (out / "docs/process/tower.md").read_text()
    plan_cmd = (out / ".claude/commands/plan.md").read_text()
    testing = (out / "docs/process/testing.md").read_text()

    canon = "skipped plan-review work=<id>-plan: tier-2-light"
    assert canon in rt and "skipped plan-review work=<id>:" not in rt
    assert canon in tower
    assert canon in plan_cmd
    assert "track_refs" in tower
    assert "docs/process/ui-hygiene.local.json" in testing
    assert "gate_modes.py restore ui-check" in testing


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
    assert "Definition of ready (project onboarding)" in (out / "docs/process/start-here.md").read_text(encoding="utf-8")


def test_template_spine_answers_and_process_work(render_ro):
    out = render_ro({"project_name": "demo"})
    answers = (out / ".copier-answers.yml").read_text()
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
