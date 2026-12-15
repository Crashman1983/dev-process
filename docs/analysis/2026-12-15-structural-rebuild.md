# Structural rebuild · One source per rule, phase questions, first effect measurement

Release plan · 2026-12-16 · base: main at the previous release's tag (`c6a9559d`) · status: **plan only**, no implementation, model run or release is authorized by this document · Tier 3 (dispatch and attestation change; gate code)

Route per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung): Codex plan review in a fresh session, refute before the first code round (rule text that narrows or replaces a check), Codex code review in a fresh session. Claude builds and fixes.

## Goal

Rebuild the review and work instructions so that every process rule has exactly one source and is rendered into every route, each phase asks a few concrete questions instead of long directives, and the delivered words drop on every route without losing a protection. Measure the effect for the first time with studies that each carry their own verdict.

## Owner's scope (as given)

1. One source per rule, rendered per adapter ([#483](https://github.com/Crashman1983/dev-process/issues/483)): Claude commands, `.agents` skills, Codex prompts (`_dispatch_codex.py`, `make_review_bundle.py`), Copilot, Antigravity.
2. B: a BLOCK with only MAJOR findings goes back ONCE to the same reviewer, naming the contradiction; a still-BLOCK stays block; never auto-pass.
3. C: the "strongest contrary evidence" rule reaches every reviewer prompt on every route.
4. Reviewer and refuter roles separated, with a pre-submit verdict consistency check.
5. Phase questions replace generic instructions (brainstorm, plan, implement, self-check, review, repair).
6. Fix hierarchy for recurring defects: product → test → machine check → replace instruction → new rule last.
7. Trimming: anecdotes into tests, stack-specific rules only where the stack applies, machine-checked format text minimal.
8. UI in three dimensions (technical, usability, design quality); the implementer improves the first render before review; a blind Sol-vs-Astra comparison including the owner's own judgement (design only; runs later).
9. Optional, separable: [#558](https://github.com/Crashman1983/dev-process/issues/558) (one worker plan → execute → first fix with dispatcher review stops).

**Hard acceptance (owner).** Delivered words drop on every route, measured on renders of the previous tag and the new head (default, all modules, Copilot). No protection is lost; a protection map accounts for every removed or replaced sentence.

## Non-goals

- No duty retirement, threshold change, cap change or removal of a hold, veto, gate or review. Trimming relocates protection (test, machine check or remaining text); it retires nothing. Retirement stays an owner decision no earlier than the roadmap's last release.
- No JSON review result redesign, no new report schema, no `notes` field. The Codex draft on `codex/plan-v2.134` (JSON review response, J readiness) is not part of this release.
- No remote worker, publish step, fallback or critical-hold work.
- No new required form, report, session or routine checklist. The phase questions replace text; they add no field.
- No model-policy change and no default switch of a design model (the Sol-vs-Astra comparison is design only).

## Current state (file:line on the base, paths under `template/`)

1. **Three hand-kept copies per command.** `.claude/commands/review.md` (682 words), `.agents/skills/review/SKILL.md` (527) and `.github/prompts/review.prompt.md` (426) paraphrase the same rules differently (for example "verify every blocking finding … against What blocks, including its score threshold of 80" against "against the >=80 rubric"). The template has no `{% include %}`, `{% import %}` or macro anywhere; parity rests on `tests/test_command_adapters.py`, which checks presence and drift of references, not one text. The same holds for plan, execute, quick and brainstorm.
2. **Runtime prompts are a fourth and fifth copy.** `dispatch.py:2140–2270` (`prompt_for`) restates phase duties already in the adapters (fix round at `:2240–2249`, review at `:2253–2269`). `_dispatch_codex.py:724–752` restates the JSON field semantics that `--output-schema` (`_schema`, `:656–678`) already enforces.
3. **C does not reach the reviewer.** "Weighs it against the strongest contrary evidence" lives only in `docs/process/verification-independence.md:256–257`. `BLOCK_RULE` (`make_review_bundle.py:748–755`), `FIRST_ROUND_RULE` (`:746–747`) and `review_prompt` carry no contrary-evidence sentence: the rendered code bundle contains the word "contrary" zero times.
4. **No verdict consistency anywhere.** `_validated` (`_dispatch_codex.py:756–778`) accepts `block` with any non-empty findings list, so a block with only MAJOR findings attests and stands as a block (its two callers: `_result_ok` at `:496`, handoff at `:1031`). No script compares verdict and severities (`form.py`, `attest.py`, `check_review.py`: no match). By `BLOCK_RULE` a MAJOR "cannot alone justify another round".
5. **The reviewer is also the attacker at Tier 2.** `TIER_TWO_BRIEF` (`make_review_bundle.py:734–744`): "the review is also the attack". The gate-code Codex prompt asks the same reviewer to refute (`_dispatch_codex.py:745–748`).
6. **Double delivery on review routes.** The bundle inlines `review-checklist.md` (4,455 words), and `/review` then tells the reviewer to re-read it (`.claude/commands/review.md:10`; same in the skill and the Copilot prompt).
7. **Stack text where the stack is absent.** A non-UI Tier 2 code bundle carries "Surfaces — the UI acceptance floor" (927 words) and a UI-evidence section (`make_review_bundle.py:1454`) whose note says "for a change with a UI surface this is a finding" (`:1781–1783`). Every code bundle carries "Required output grammar" (716 words), which `form.py` and `attest.py` check mechanically.
8. **Anecdotes in rules.** Ten "downstream" rationales in `verification-independence.md`, `review-checklist.md`, `refute.md`, `workflow.md.jinja` and `testing.md` (for example `verification-independence.md:227–228`, "a fifth of the blockers were introduced by the previous fix").
9. **Pilot of Study A** (old vs new release, 48 reviews; method and results on branch `plan/study-a`, `docs/analysis/2026-12-15-study-a-review-quality.md`). The newer wording made the reviewer stricter and wordier with no recall gain: one frozen blocker cause missed (a presence-only assertion keeping a test green), two blocks without valid grounds (a retry-vs-new-delivery fix; a cause the plan explicitly waived, raised to blocker), +31 % output tokens, +26 % wall time. Several "corrected" variants still had real defects (scorers reproduced them in five fixed variants).

**What B catches and what it does not.** None of the pilot's three failure shapes is a BLOCK with only MAJOR findings: the waiver case and the retry case had blocker-rated findings, and the miss was recall. B is a cheap structural guard against one known contradiction. The pilot shapes are addressed by wording (C, the waiver question, the consistency check of item 4) and verified only by Study A plus regression cases.

## Baseline: delivered words per route

Measured 2026-12-15 by rendering a git-free snapshot of the previous tag (copier defaults with Claude; all modules with Claude + Antigravity; Copilot), building the bundles on two synthetic Tier 2 fixtures (a non-UI change; a UI-stack change without screenshots) with the render's own `make_review_bundle.py`, and calling the render's own `prompt_for` and `review_prompt`. Whitespace words. **Delivered** = always-on context file + dispatch prompt + adapter + bundle. **Re-reads** = the documents the carrier explicitly tells the model to re-read or to attack by (the adapter's "Re-read …" list; `refute.md` where the prompt says "attack it per refute.md"). Fixture payload (plan + diff, about 500 words) is in the bundle counts and is the same on both tags. All-modules Claude routes differ from default by +2 words (context file) and are not listed twice.

| Route | Delivered | Re-reads | Target |
|---|---:|---:|---:|
| Code review T2, Claude dispatched | 7,657 | 5,735 | −30 % |
| Code review T2, UI-stack fixture, Claude | 7,600 | 5,735 | −30 % |
| Code review delta round, Claude | 7,757 | 5,735 | −30 % |
| Code review T2, Codex or Antigravity supervised | 6,638 | – | −30 % |
| Code review gate code, Codex supervised | 6,661 | 2,200 | −25 % |
| Code review T2, Antigravity skill | 7,655 | 5,735 | −30 % |
| Code review T2, Copilot prompt | 7,397 | 5,735 | −30 % |
| Plan review, Claude dispatched | 4,635 | 7,935 | −25 % |
| Plan review, Codex or Antigravity supervised | 3,566 | 2,200 | −25 % |
| Refuter brief section, code / plan (within `refute.md`) | 258 / 622 | 2,200 | −20 % |
| Brainstorm, Claude / Antigravity / Copilot | 882 / 773 / 601 | – | −20 % |
| Plan, Claude / Antigravity / Copilot | 1,424 / 1,174 / 766 | – | −20 % |
| Execute, Claude / Antigravity / Copilot | 1,230 / 1,145 / 709 | 1,280 | −20 % |
| Fix round, Claude dispatched | 1,243 | 1,280 | −20 % |
| Quick, Claude / Antigravity / Copilot | 890 / 845 / 565 | – | −20 % |

Carriers: context file 311 (Claude), 688 (`AGENTS.md`), 531 (Copilot two files); bundles: code 6,440, delta 6,540, plan 3,406; Codex prompts: code 198, plan 160, gate 221; dispatch prompts 224–370.

**Hard rule:** delivered words fall on every route; re-reads fall on every route where they are non-zero and stay zero elsewhere; no offset between routes or columns, and no win by swapping inline text for a pointer the reader must then follow. **Targets** are aims for the plan review to challenge; missing a target is reported, not a block. T0 re-measures this table with an in-repo fixture and pins it; the pinned file, not this table, is the acceptance reference.

## Design

### 1 · One source per rule

**Source.** One short plain-Markdown file per rule or phase under `template/docs/process/rules/` (for example `review-judgment.md`, `phase-plan.md`), a few sentences each. It ships into every project like the other process docs. Its text is the only copy.

**Rendering.**
- Static adapters become `.jinja` files and `{% include %}` the rule files (copier's loader root is the repository root, so the path is `template/docs/process/rules/<id>.md`). Each adapter keeps only what differs per harness: front matter, tool syntax, command lines, permissions.
- Runtime prompts read the same files: one small reader in `scripts/process/` returns a rule's text by id. `make_review_bundle.py`, `_dispatch_codex.py` and `dispatch.py` use it instead of holding text; `FIRST_ROUND_RULE`, `BLOCK_RULE`, `DELTA_ROUND_RULE` and `TIER_TWO_BRIEF` become reads. This works unrendered too, so tests that load gates straight from `template/` (`tests/conftest.py`) keep working, and a `git archive` snapshot of `copier.yml` + `template` (the measurement and study renders) contains the source.
- Owner documents (`verification-independence.md`, `refute.md`, `workflow.md`) link or include the rule where they state it and keep only rationale that is not a rule.
- Rule files are template-owned. Project changes stay in the existing `.local` overlays, unchanged.

**Parity, by machine.** One test renders default, all modules and Copilot and asserts, from a route map held in the test, that each rule's text appears verbatim in every carrier that needs it (static file or built prompt), and that no rule sentence appears in a template file outside `rules/` (a copy check by normalised sentence).

**Spike in T1 (risks to settle first).** `{% include %}` from adapters under conditional directory names; `copier update` of an existing project (the adapter suffix changes to `.jinja`); a rule file containing Jinja-like braces; Windows paths in the portable smoke. **Fallback (cut list 3):** a repo-side generator writes the adapters from the rule files and commits them, with the same parity test.

### 2 · B: a block without a ground goes back once

- **Predicate, apart from `_validated`.** `_validated` stays a pure shape check with its two callers (Study A's validity class also uses it). A new pure function `verdict_grounds(result)` beside it returns the grounds for a block: a `blocker` finding, a `Usability: limited` or `Usability: not usable` line in `criteria`, an `AC-<id>: unproven` line, or a refute line that reports a defect (not `survives:`). T2 first enumerates every encoded ground from the source (tier mismatch, D9 veto, unproven criterion, refute defect, evidence hold) and adds any missed; a ground the predicate cannot recognise counts as a ground, so the check never turns a valid block into a contradiction.
- **Return once (supervised Codex and Antigravity).** In handoff, before attesting: a `block` with no ground → write `returned: <reason>` into the run record atomically, then relaunch the review with the same model, effort, schema and binding (bundle digest, base, head) and the original prompt plus one sentence: "Your verdict is BLOCK but no finding is a blocker (only MAJOR: <titles>). Raise a finding to blocker with its input, path and wrong outcome, or return PASS and keep the majors as residuals." Session resume is used where the harness offers it, otherwise a fresh launch; "same reviewer" means same model, settings and binding.
- **Second answer.** BLOCK → attested as block, with or without a new ground. PASS → attested as the reviewer's own pass. Missing, invalid, timed out or unavailable → the original block is attested; this is never an availability fallback. The marker makes a second return impossible.
- **Out of scope:** a `pass` that lists a blocker finding is not returned or rewritten by the dispatcher in this release (no verdict rewrite the owner did not ask for); the pre-submit check of item 4 names it to the reviewer.

### 3 · C on every route

The review judgment rule carries one sentence, phrased as a weighing (no new output, since the supervised JSON has no place for it and the pilot's reviewer was already wordier): "Weigh each blocker against the strongest contrary evidence (a test, a guard, the plan's scope or waiver); block only if it still holds." It reaches the bundle preamble, the Codex and Antigravity prompts, the three review adapters, the verifier step and the plan-review prompt. The parity test pins it on every review route. It is paid for on the same route by deleting the re-read of the checklist (finding 6) and the paraphrased block-verification sentence in each adapter.

### 4 · Reviewer and refuter separated; pre-submit check

- **Roles.** The refuter attacks: it produces candidate failures with input, path and observed result, and never a verdict or a severity. The reviewer judges: it weighs every candidate against contrary evidence, assigns severities and gives the verdict. Where a separate refute is due today (gate code, Tier 3), the sessions stay as they are and the reviewer receives the refuter's lines as evidence.
- **Tier 2.** The four attack questions leave the reviewer's preamble and become the refuter rule. Whether Tier 2 gets its own refuter call is an open owner question below; without an answer, Tier 2 stays one call whose prompt names the two roles in order (attack first, then judge the attack), which keeps cost flat.
- **Pre-submit check.** The last review question: "Does your verdict match your severities? A block needs a blocker, a veto or an unproven criterion; a pass has none." On the form route, `form.py report verdict` and `attest.py --dry-run` print the contradiction found by `verdict_grounds` (same function). They print, they do not refuse: a block is never prevented, and a contradictory pass is already refused where an unproven criterion or veto stands.

### 5 · Phase questions

Each phase gets three to five concrete questions as one rule file, rendered into its adapter, its dispatch prompt and the matching `workflow.md` section. They replace the generic directive paragraphs; commands, report grammar and stops stay. Draft set, for the plan review to sharpen:

| Phase | Questions |
|---|---|
| Brainstorm | Who uses it, and what do they see when it works? Which two designs are viable, and what does each cost? What is out of scope? |
| Plan | What must a user observe for each criterion? Which nearby input must behave differently? Who else reads or writes what you change (search and hits)? Which test goes red if it breaks? Which step cannot be undone? |
| Implement | Does each new test fail before your change? Where else does the same cause live? What did you not run? |
| Self-check | Which criterion has no test that goes red? What does your first render show against the intent, and what did you improve? What did you assume without reading? |
| Review | What does the change promise? Which input breaks it (input, path, wrong outcome)? What is the strongest evidence that it holds? Did the plan waive it? Does your verdict match your severities? |
| Repair | What is the first effect that differs before and after the repair? Where else does the cause live? Which test proves the class? Which level of the fix hierarchy applies? |

### 6 · Fix hierarchy

One rule file, used by the Repair questions, the Debug section (`workflow.md.jinja:139`, whose third-fix trigger already lands at the test level: an invariant record with its table test, kept) and MAINTAINING.md for template changes: remove the cause in the product; else add or sharpen a test; else a machine check; else replace an instruction; a new rule last. A plan that adds a rule sentence names why the earlier levels do not apply; the plan review asks it. No gate.

### 7 · Trimming

- **Anecdotes → tests.** Each "downstream" rationale becomes the docstring or name of the regression test that holds the protection; the rule keeps its sentence, not its story. Where no test exists, the anecdote stays until one does.
- **Stack-conditional text.** The checklist's Surfaces section (927 words) is left out only when the change is provably not UI: the project declares its UI paths and the diff touches none of them and no file with a UI extension (markup, style, component or native view sources). An undeclared or unknown case keeps the whole floor. The D8 "no screenshots" hint stays as it is on every code bundle ("the hint stands whatever the plans say", `make_review_bundle.py:1781`). Other stack-specific checklist parts follow the same rule.
- **Format text.** The bundle's output grammar shrinks to the `form.py` command and the field list the reviewer writes; what `form.py`/`attest.py` check is not restated. The Codex prompt drops field semantics the schema enforces and keeps only the meanings a schema cannot carry (origin, follow-up issue).
- **Checklist to questions.** Each checklist section keeps its questions and loses its prose; the sections that duplicate the kernel or the DoD point to them once.

### 8 · UI in three dimensions

- **Technical:** renders, no clipped or overflowing text at the stress size, accessible names. Checked by machine where a check exists (geometry, contrast); otherwise a reviewer finding.
- **Usability:** the six D9 keys, unchanged, with their veto.
- **Design quality:** hierarchy, spacing, grouping, typography against the stated intent. A reviewer finding (at most MAJOR unless it breaks a D9 key), no new key, no new grammar line.
- **First render.** The self-check question makes the implementer look at the first render and fix the worst problem before review. No extra screenshot or form.
- **Blind comparison (design only, Study C).** Below; it runs after this release.

### 9 · #558 (stretch, separable)

Depends on the fenced publish step, which is not on main. Ships only if that step lands first and items 1–8 are green; otherwise it moves out unchanged. If built: an opt-in mode in which the dispatcher stops the worker after plan and after execute, launches the independent review, and resumes the same session for the first repair; review round 2 and later always start a fresh session.

## Protection map method

One row per removed, moved or reworded sentence, as in the previous release's map: old `file:line` → new location; the sentence's opening words; the failure it protected, with its source (commit, issue or incident found by `git log -L` on the section); where the protection lives now (test id, machine check, or remaining text at `file:line`, reaching the **same reader**). Rules:

- A row with no named location stops that removal. "None" is allowed only for pure rationale and says why.
- A moved rule counts as kept only if the new carrier reaches the same reader on every route where the old one did (the parity test's route map shows it).
- Anecdote rows name the test that now carries the incident.
- The map is committed with the change and is reviewed and refuted with it.

## Acceptance and independent enforcement

| ID | Criterion | Proof |
|---|---|---|
| AC-1 | Every rule file renders verbatim into every carrier the route map lists, on default, all-modules and Copilot renders; no rule sentence exists twice in template source outside `rules/`. | `tests/test_rule_parity.py` (new), red on a hand edit in one adapter. |
| AC-2 | Delivered words and re-reads are each strictly lower than the pinned previous-tag value on every route. | `tests/test_route_words.py` (new) against the pinned baseline file. |
| AC-3 | A block whose findings are only MAJOR is relaunched once with the contradiction sentence; a second block is attested as block; a second pass is attested as pass; a failed second launch attests the original block; no third launch. | `tests/test_dispatch_codex.py`, fixture `review_repo` with a scripted CLI. |
| AC-4 | A block with a D9 veto, an unproven criterion, a refute defect or a tier mismatch and no blocker finding is not relaunched; a pass is never relaunched or rewritten. | Same file, one case per ground. |
| AC-5 | The contrary-evidence sentence is in every review carrier (bundle, Codex, Antigravity, three adapters, plan review). | AC-1 route map. |
| AC-6 | `form.py report verdict` and `attest.py --dry-run` name a verdict/severity contradiction and still allow the block. | `tests/test_form.py`, `tests/test_attest.py`. |
| AC-7 | A provably non-UI change (declared UI paths untouched, no UI extension) gets no Surfaces section; an undeclared UI-stack change keeps the full floor and the D8 hint; a UI change with seeded screenshots keeps the floor and the D9 block. | `tests/test_review_bundle.py`, three cases. |
| AC-8 | Every row of the protection map names a test, check or text location that exists at head. | Map review + refute; a script lists missing anchors. |
| AC-9 | Each study reports its own verdict against rules frozen before its runs; no study offsets another. | Study documents, results section. |

## Tasks, in order

- [ ] **T0 · Measurement harness (small).** Commit `tools/route_words.py` (render the three projects from a `git archive` snapshot of `copier.yml` + `template` at a tag or the worktree; any new source must live under `template/` so the snapshot carries it; build bundles on an in-repo fixture under `tests/fixtures/route-words/`, count per carrier and route) and pin the previous tag's counts in `tests/fixtures/route-words/baseline.json`. The fixture adds a UI case with seeded screenshots so the UI route carries its D9 block.
- [ ] **T1 · First slice: one rule, every review route.** Spike the include and the runtime reader (section 1's list). Move `FIRST_ROUND_RULE` + `BLOCK_RULE` with C folded in into one rule file, `rules/review-judgment.md`; render it into the bundle preamble, `review_prompt` (code, plan, gate), and the Claude, Antigravity and Copilot review adapters; delete the adapter paraphrases and the checklist re-read. Land AC-1 for this one rule and AC-2 for the review routes. This proves single-source rendering into static and runtime carriers before anything else moves. Decide here between include-at-render and the fallback generator.
- [ ] **T2 · Consistency predicate and B.** Enumerate the encoded block grounds from source, write `verdict_grounds`, wire return-once into handoff with the marker, and print the contradiction on the form route (AC-3, AC-4, AC-6).
- [ ] **T3 · Phase questions.** One rule file per phase into adapters, `prompt_for` and `workflow.md`; replace the directive paragraphs; protection map rows.
- [ ] **T4 · Trimming.** Stack-conditional bundle sections, output grammar, Codex field text, checklist to questions, anecdotes to tests (AC-7); protection map rows.
- [ ] **T5 · Roles and fix hierarchy.** Refuter rule and reviewer judge rule; Tier 2 per the owner's answer; fix hierarchy rule and its three users.
- [ ] **T6 · UI dimensions** in the review and self-check questions and the checklist's Surfaces section.
- [ ] **T7 · Corpus and Study A** (below), then Study B. Study C design only.
- [ ] **T8 · Stretch: #558**, only under section 9's condition.
- [ ] **T9 · Package.** Full measurement table old/new, protection map, release notes in English and German, `Changed sections` line.

Targeted tests per task only (the files named in the ACs plus `tests/test_command_adapters.py`, `tests/test_adapters.py`, `tests/test_core_docs.py`); the full suite runs in the release step.

## Activation and measurement

The rebuilt text ships as default text in this release, like the previous wording release, guarded by AC-1 to AC-8. The studies measure the effect; whether a failed study blocks the release is an open owner question.

**Budget.** 160 runs: Study A 48, Study B 48, Study C 24, scoring 40 (A 16, B 16, C 8). Every scored output and every scoring call counts; retries only for launcher failures, inside the budget.

**Corpus first.** The pilot's 12 cases become the **development set**: the shapes that failed (presence-only assertion missed; block on a clean retry-vs-delivery fix; waived cause raised to blocker; "fixed" variants with real residual defects) are regression cases while the wording is written, and they are never scored for a verdict. Each fixed variant is cleaned by fixing the defects the pilot's scorers reproduced and then probed adversarially (deterministic probes plus one maintainer pass) before any study uses the corpus. Study A uses 12 **new** cases in the same classes, frozen and probed the same way before the first run.

**Study A · review quality** (48). Method of the pilot reused: two renders (previous tag, this head), first-round Tier 2 code review, one model and effort, sandboxed reviewer, blind two-stage scoring. Hard rules frozen before the run: no newly missed blocker cause; no new block without valid grounds; output tokens per run not above the old arm's median. Verdict per rule, published per pair.

**Study B · first solution** (48). 12 new tasks × 2 renders × 2 phases (first plan, first code), frozen before review feedback; independent oracle tests per task. Hard rule: no task with a new material miss; direction reported as fewer tasks with a miss.

**Study C · visual first render, design only** (24). 6 UI tasks × 2 design models (Sol, Astra) × 2 renders; same renderer, content, sizes and time limit per task. Blind pairs scored on the three dimensions; the owner ranks the same blind pairs as a separate, named judgement. Runs after this release; the design is frozen in this release.

No study compensates another. An incomplete study is inconclusive with its missing runs in the denominator.

## Risks

- **Copier import behaviour** under update and conditional paths. The T1 spike decides; fallback is the generator.
- **Shorter text loses a protection silently.** Protection map, parity route map and the refute pass; the Regression lens of MAINTAINING applies to every touched section.
- **Return-once doubles a slow review** or masks an outage. The marker allows one return; an unavailable second launch attests the original block and never enters fallback.
- **A valid block without a blocker finding** is treated as a contradiction. The predicate counts any ground it cannot parse as a ground, and AC-4 pins each known one.
- **Overfitting to the pilot.** Pilot cases are development only; Study A scores new cases.
- **Stricter, wordier reviewer again.** Study A's token rule and the verdict/severity question target the pilot's shape.

## Cut list (first cut first, when a mechanism leaks in review twice)

1. A separate Tier 2 refuter call (if the owner chose it): back to one call with the two roles named in order.
2. Return-once on Antigravity, then return-once altogether: the predicate stays and marks the block report with the contradiction for the steward. Never an auto-pass.
3. Include-at-render: a repo-side generator writes the adapters from the rule files, same parity test.
4. Checklist-to-questions rewrite: keep the checklist text; stack-conditional sections and the removed re-read carry the word drop.
5. UI design-quality wording: keep technical and usability as today.
6. #558, entirely.

Never cut: AC-1, AC-2, the protection map, C on every route, the consistency predicate.

## Decisions

(The owner adds decision lines here.)

## Open questions for the owner

1. **Does a failed study block the release?** Recommendation: Study A's hard rules gate the review wording (a violation reverts the review rule files to the previous text before release); B and C inform only.
2. **Tier 2: a separate refuter call?** It adds one model call per Tier 2 review. Recommendation: no extra call in this release (one call, roles named in order); Study A then measures the separation in wording only.
3. **Corpus building and probing by model sessions:** inside or outside the 160 runs? Recommendation: outside (they produce no scored output), reported with their count.
