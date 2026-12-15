# Structural rebuild · One source per rule, phase questions, first effect measurement

Release plan · 2026-12-15, revised after review round 1 · base: main at the previous release's tag (`c6a9559d`) · status: **plan only**, no implementation, model run or release is authorized by this document · Tier 3 (dispatch and attestation change; gate code)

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

1. **Three hand-kept copies per command.** `.claude/commands/review.md` (682 words), `.agents/skills/review/SKILL.md` (527) and `.github/prompts/review.prompt.md` (426) paraphrase overlapping rules differently (Claude: "verify every blocking finding with a fresh subagent against What blocks, including its score threshold of 80"; skill: "against the >=80 rubric"; the Copilot prompt carries no fresh-subagent instruction at all). The template has no `{% include %}`, `{% import %}` or macro anywhere; parity rests on `tests/test_command_adapters.py`, which checks presence and drift of references, not one text. The same holds for plan, execute, quick and brainstorm.
2. **Runtime prompts partly restate the adapters.** `dispatch.py:2140–2270` (`prompt_for`) restates phase duties also in the adapters (fix round at `:2240–2249`, review at `:2253–2269`). `review_prompt` already imports `FIRST_ROUND_RULE` from the bundle writer (`_dispatch_codex.py:724–731`, a single source today); it restates field shapes that `--output-schema` (`_schema`, `:656–678`) enforces, next to meanings the schema cannot carry.
3. **C does not reach the reviewer.** "Weighs it against the strongest contrary evidence" lives only in `docs/process/verification-independence.md:256–257`. `BLOCK_RULE` (`make_review_bundle.py:748–755`), `FIRST_ROUND_RULE` (`:746–747`) and `review_prompt` carry no contrary-evidence sentence: the rendered code bundle contains the word "contrary" zero times.
4. **No verdict consistency anywhere.** `_validated` (`_dispatch_codex.py:756–778`) accepts `block` with any non-empty findings list, so a block with only MAJOR findings attests and stands as a block (its two callers: `_result_ok` at `:496`, handoff at `:1031`). No script compares verdict and severities (`form.py`, `attest.py`, `check_review.py`: no match). By `BLOCK_RULE` a MAJOR "cannot alone justify another round".
5. **The reviewer is also the attacker at Tier 2.** `TIER_TWO_BRIEF` (`make_review_bundle.py:734–744`): "the review is also the attack". The gate-code Codex prompt asks the same reviewer to refute (`_dispatch_codex.py:745–748`).
6. **Double delivery on review routes.** The bundle inlines `review-checklist.md` (4,455 words), and `/review` then tells the reviewer to re-read it (`.claude/commands/review.md:10`; same in the skill and the Copilot prompt).
7. **Stack text where the stack is absent.** Without a section map (`docs/process/review-sections.local.json`, `make_review_bundle.py:81,507–554`, fail closed) a non-UI Tier 2 code bundle carries "Surfaces — the UI acceptance floor" (927 words, section body without heading) and a UI-evidence section (`make_review_bundle.py:1454`) whose note says "for a change with a UI surface this is a finding" (`:1781–1783`). Every code bundle carries "Required output grammar" (716 words, section body), partly checked by `form.py` and `attest.py`, partly the executable command sequence (same-bundle `attest.py`, dry run before commit, second-lens round argument; `make_review_bundle.py:388–441`).
8. **Anecdotes in rules.** Ten "downstream" rationales in `verification-independence.md`, `review-checklist.md`, `refute.md`, `workflow.md.jinja` and `testing.md` (for example `verification-independence.md:227–228`, "a fifth of the blockers were introduced by the previous fix").
9. **Pilot of Study A** (old vs new release, 48 reviews; method and results on branch `plan/study-a`, `docs/analysis/2026-12-15-study-a-review-quality.md`). The newer wording made the reviewer stricter and wordier with no recall gain: one frozen blocker cause missed (a presence-only assertion keeping a test green), two blocks without valid grounds (a retry-vs-new-delivery fix; a cause the plan explicitly waived, raised to blocker), +31 % output tokens, +26 % wall time. Several "corrected" variants still had real defects (scorers reproduced them in five fixed variants).

**What B catches and what it does not.** None of the pilot's three failure shapes is a BLOCK with only MAJOR findings: the waiver case and the retry case had blocker-rated findings, and the miss was recall. B is a cheap structural guard against one known contradiction. The pilot shapes are addressed by wording (C, the waiver question, the consistency check of item 4) and verified only by Study A plus regression cases.

## Baseline: delivered words per route (preliminary)

Measured 2026-12-15 by rendering a git-free snapshot of the previous tag (copier defaults with Claude; all modules with Claude + Antigravity; Copilot), building bundles on two synthetic Tier 2 fixtures (a non-UI change; a UI-stack change without screenshots) with the render's own `make_review_bundle.py`, and calling the render's own `prompt_for` and `review_prompt`. Whitespace words. **Delivered** = always-on context file + dispatch prompt + adapter + bundle. **Re-reads** = only the adapter's explicit "Re-read …" list, plus `refute.md` where a prompt says "attack it per refute.md". Fixture payload (plan + diff, about 500 words) is included and the same on both tags.

**This table is not the acceptance reference.** Review round 1 showed its gaps: supervised Codex and Antigravity collapsed into one row; refuter rows are section-body excerpts, not the standalone refuter route; `agents_md` alone, warm Tier 2 plan review, the post-pass P..H review are missing; second-level pointers (for example the supervised prompt's pointer to the repository-text rule in `mandatory-rules.md`) are not counted. T0 replaces it (below).

| Route (preliminary) | Delivered | Re-reads |
|---|---:|---:|
| Code review T2, Claude dispatched | 7,657 | 5,735 |
| Code review T2, UI-stack fixture, Claude | 7,600 | 5,735 |
| Code review delta round, Claude | 7,757 | 5,735 |
| Code review T2, supervised (Codex prompt + bundle; Antigravity uses the same prompt) | 6,638 | not counted |
| Code review gate code, Codex supervised | 6,661 | 2,200 |
| Code review T2, Antigravity skill | 7,655 | 5,735 |
| Code review T2, Copilot prompt | 7,397 | 5,735 |
| Plan review, Claude dispatched | 4,635 | 7,935 |
| Plan review, supervised | 3,566 | 2,200 |
| Refuter brief, section bodies code / plan | 258 / 622 | 2,200 |
| Brainstorm, Claude / Antigravity / Copilot | 882 / 773 / 601 | – |
| Plan, Claude / Antigravity / Copilot | 1,424 / 1,174 / 766 | – |
| Execute, Claude / Antigravity / Copilot | 1,230 / 1,145 / 709 | 1,280 |
| Fix round, Claude dispatched | 1,243 | 1,280 |
| Quick, Claude / Antigravity / Copilot | 890 / 845 / 565 | – |

Carriers (whole files unless marked): context file 311 (Claude), 688 (`AGENTS.md`), 531 (Copilot two files); bundles: code 6,440, delta 6,540, plan 3,406; Codex prompts: code 198, plan 160, gate 221; dispatch prompts 224–370. The all-modules render differs from defaults by +2 words on Claude routes.

**Targets (aims, not acceptance):** review routes −30 %, plan review and refuter −25 %, other routes −20 %.

### Route manifest and counting rule (T0, binding for AC-2)

- **Manifest from entry points.** T0 derives one row per actual entry point: each harness value of `copier.yml` (`claude`, `antigravity`, `claude+antigravity`, `copilot`, `agents_md` alone) × each command; each `prompt_for` branch (brainstorm, plan, execute, warm execute with its Tier 2 plan check, quick, fix round, review with and without attestation, plan review); supervised Codex and supervised Antigravity separately (code, plan, gate code); the standalone refuter (code and plan, gate-code fix re-refute); first-round, delta and post-pass P..H code bundles; the plan bundle. A test checks both directions: every entry point has a row, every row has an entry point.
- **What counts.** The complete delivered input at the final carrier (context file, prompt, adapter, bundle, runtime output the model is handed), plus every required read reached transitively through any pointer ("read", "re-read", "follow", "attack per", "per <doc>"), counted once per route. A new pointer counts its target.
- **Separate rows** whenever delivered bytes or read obligations differ. Projects: module-off fixture (the tests' default) and copier defaults are separate renders, plus all modules and Copilot and `agents_md`.
- **AC-2.** Per row and column: strictly lower than the pinned previous-tag value where it is non-zero; equal is allowed only where re-reads are zero. No offset between rows or columns.

## Design

### 1 · One source per rule

**Source.** One short plain-Markdown file per rule or phase under `template/docs/process/rules/` (for example `review-judgment.md`, `phase-plan.md`), a few sentences each. It ships into every project like the other process docs. Its text is the only copy.

**Rendering.**
- Static adapters become `.jinja` files and `{% include %}` the rule files (copier's loader root is the repository root, so the path is `template/docs/process/rules/<id>.md`). Each adapter keeps only what differs per harness: front matter, tool syntax, command lines, permissions.
- Runtime prompts read the same files: one small reader in `scripts/process/` returns a rule's text by id. `make_review_bundle.py`, `_dispatch_codex.py` and `dispatch.py` use it instead of holding text; `FIRST_ROUND_RULE`, `BLOCK_RULE`, `DELTA_ROUND_RULE` and `TIER_TWO_BRIEF` become reads. This works unrendered too, so tests that load gates straight from `template/` (`tests/conftest.py`) keep working, and a `git archive` snapshot of `copier.yml` + `template` (the measurement and study renders) contains the source.
- Owner documents (`verification-independence.md`, `refute.md`, `workflow.md`) link or include the rule where they state it and keep only rationale that is not a rule.
- Rule files are template-owned. Project changes stay in the existing `.local` overlays, unchanged.

**Rule → phase → final carrier.** T1 writes the map: each rule, the phases that need it (first round, delta, plan review, refute, fix, execute …) and the final input that carries it (built first-round, delta or plan bundle, built prompt, rendered adapter). A rule that one phase must not get (for example the first-round order in a delta round) is mapped as absent there, so it is neither lost nor delivered twice in one invocation.

**Parity, by machine.** One test renders the manifest's projects, builds the actual first-round, delta and plan bundles and prompts, and asserts per the map that each rule's text is present where mapped and absent where not, and that no rule sentence appears in a template file outside `rules/`. The plan-bundle extractor (`_plan_review_checklist`, `make_review_bundle.py:557–609`) keeps its structural markers (headings, `**Plan decides:**` blocks, bullet prefixes); a task that changes them updates the extractor in the same commit. The tests also assert that the built plan bundle still carries each plan-review stop, for example the fresh-worktree dry-run stop (`review-checklist.md:120–124`). Paraphrases cannot be found by sentence matching; they are part of the protection-map review.

**Spike in T1 (risks to settle first).** `{% include %}` from adapters under conditional directory names; `copier update` of an existing project (the adapter suffix changes to `.jinja`); a rule file containing Jinja-like braces; Windows paths in the portable smoke. **Fallback (cut list 3):** a repo-side generator writes the adapters from the rule files and commits them, with the same parity test.

### 2 · B: a block without a blocker goes back once

- **Trigger.** A supervised review result that is valid (`_validated`, unchanged) with verdict `block` and no `blocker` finding. The dispatcher does **not** classify stops, vetoes or other grounds: the trigger is the plain shape, and the reviewer decides on return.
- **Inside the same invocation.** The return runs as a second turn of the same supervised invocation: same run record, same review-slot ownership, same stop path (stop kills it like any review), its own entry in the invocation's journal written before the launch. Restart recovers from that journal entry: a recorded but unfinished return is finished or abandoned, never launched again. No separate launch from handoff.
- **Return prompt.** "Your verdict is BLOCK but no finding is rated blocker (only MAJOR: <titles>). Reconcile: either keep BLOCK and state the ground (rate the finding blocker with input, path and wrong outcome, or state the stop that holds, such as a tier mismatch or a veto), or return PASS and keep the majors as residuals."
- **Selected answer.** The second answer is selected only if it is valid and consistent: `block`, or `pass` with no blocker finding. A `pass` that lists a blocker, a missing, invalid or timed-out second answer, or a stop during the return → the **original block** is attested. Never a third turn, never auto-pass, never an availability fallback. Exit receipt and result digest bind to the selected answer; the other answer is kept as evidence.
- **Form route.** Not returned; the pre-submit check (item 4) names the contradiction to the reviewer.

### 3 · C on every route

The review judgment rule carries one sentence, phrased as a weighing (no new output, since the supervised JSON has no place for it and the pilot's reviewer was already wordier): "Weigh each blocker against the strongest contrary evidence (a test, a guard, the plan's scope or waiver); block only if it still holds." It reaches the bundle preamble, the Codex and Antigravity prompts, the three review adapters and the plan-review prompt.

**Fresh verifier, in the same rule.** The canonical judgment rule also carries the existing verification duty (`verification-independence.md:247–261`): before a block is attested, a fresh process checks each blocking finding against the bundle, weighs the strongest contrary evidence and scores it (0, 25, 50, 75, 100; block at 80 or more). The map pins both texts on every route that requires the step today: the **invoke instruction** to the reviewer (Claude and Antigravity review adapters; the Copilot route as the map shows it today) and the **verifier's own instruction**. The adapters' paraphrases are replaced by the rule, not deleted without it. C is paid for on the same route by removing the duplicate checklist re-read (finding 6).

### 4 · Reviewer and refuter separated; pre-submit check

- **Roles.** The refuter attacks: it reports scenarios with input, path and observed result, without severity. The reviewer judges: it weighs each scenario against contrary evidence and assigns severity to the **unchanged scenario IDs and evidence** before the existing `REFUTE` record is written. `refute_line.py` and its output contract stay unchanged (`refute_line.py:46–81`, `tests/test_refute_line.py`).
- **Existing triggers carried explicitly** (`refute.md:17–28`): Tier 3 and gate code at any tier before the first review round; Tier 2 where the plan names data loss or concurrency; a fix that changes gate code is refuted again. T5 tests that each trigger still launches or asks for the refute and that the reviewer receives its evidence.
- **Tier 2 without a trigger.** No extra call in this release (lead decision below). The four attack questions leave the reviewer's preamble as the refuter rule; the Tier 2 review prompt includes that rule and names the two roles in order (attack, then judge).
- **Pre-submit check.** The last review question: "Does your verdict match your severities? A block needs a blocker or a stated stop or veto; a pass has none." On the form route, `form.py report verdict` and `attest.py --dry-run` print a block without a blocker finding and a pass with one. They print, they do not refuse a block.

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
- **Stack-conditional text.** No new path or extension heuristic. Automatic omission of Surfaces stays with the existing base-owned section map (`review-sections.local.json`, fail closed on missing or invalid map). Without a map the section ships; the review rule lets the reviewer skip it when the change's effects establish no UI surface, and say so in one line. Base/head UI discovery and design-contract paths stay as they are; the D8 hint stays.
- **Format text.** Each output route keeps one compact, executable example (form route: the same-bundle `form.py`/`attest.py` commands, dry run then commit, the second-lens round argument; supervised route: one JSON example) and the judgment needed to produce the evidence (how to write the AC, `UX`/`SCREEN`/`DELTA`/`Usability` lines, what makes a test go red). Prose that only restates what `form.py`, `attest.py` or the schema already reject goes.
- **Checklist to questions.** Each checklist section keeps its questions and loses its prose; the sections that duplicate the kernel or the DoD point to them once.

### 8 · UI in three dimensions

- **Technical:** renders, no clipped or overflowing text at the stress size, accessible names. Checked by machine where a check exists (geometry, contrast); otherwise a reviewer finding.
- **Usability:** the six D9 keys, unchanged, with their veto.
- **Design quality:** hierarchy, spacing, grouping, typography against the stated intent or approved reference. No new key, no new grammar line.
- **Severity:** the existing blocker rubric applies to all three dimensions (a confirmed miss of the core goal, such as a reference the task exists to match, can block); the D9 veto is unchanged; no MAJOR cap.
- **First render.** The self-check question makes the implementer look at the first render and fix the worst problem before review. No extra screenshot or form.
- **Blind comparison (design only, Study C).** Below; it runs after this release.

### 9 · #558 (stretch, separable)

Depends on the fenced publish step, which is not on main. Ships only if that step lands first and items 1–8 are green; otherwise it moves out unchanged. If built: an opt-in mode in which the dispatcher stops the worker after plan and after execute, launches the independent review, and resumes the same session for the first repair; review round 2 and later always start a fresh session.

## Protection map method

One row per removed, moved or reworded sentence, as in the previous release's map: old `file:line` → new location; the sentence's opening words; the failure it protected, with its source (commit, issue or incident found by `git log -L` on the section); where the protection lives now (test id, machine check, or remaining text at `file:line`, reaching the **same reader**). Rules:

- A row with no named location stops that removal. "None" is allowed only for pure rationale and says why.
- A moved rule counts as kept only if the new carrier reaches the same reader on every route where the old one did (the parity test's route map shows it).
- Anecdote rows name the test that now carries the incident.
- The map is committed with the change. A script checks only that each named anchor exists. Whether the protection is adequate (the original failure, equivalent enforcement or instruction, delivery to the same reader, paraphrases) is judged by the plan review, the code review and the refute.

## Acceptance and independent enforcement

| ID | Criterion | Proof |
|---|---|---|
| AC-1 | Per the rule → phase → carrier map, each rule is present in every built first-round, delta and plan bundle, prompt and rendered adapter where mapped and absent where not; no rule sentence exists twice in template source outside `rules/`; the plan bundle still carries each plan-review stop (fresh-worktree dry run included). | `tests/test_rule_parity.py` (new), red on a hand edit in one adapter and on a dropped extractor marker. |
| AC-2 | The route manifest covers every entry point and only entry points; per row, delivered words and transitive required reads are strictly lower than the pinned previous-tag value where non-zero, equal only at zero re-reads. | `tests/test_route_words.py` (new) against T0's pinned file. |
| AC-3 | Supervised block with only MAJOR findings: one return in the same invocation; a consistent second answer is attested; tests cover a stop during the return, an invalid second answer (original block attested, no third turn), a second `pass` listing a blocker (original block), restart with a recorded return, receipts bound to the selected answer. | `tests/test_dispatch_codex.py` with `review_repo` and a scripted CLI. |
| AC-4 | A tier mismatch reported as MAJOR-only BLOCK is returned and its re-stated BLOCK stands; a genuinely ungrounded MAJOR-only BLOCK returned as PASS is attested as pass; a block with a blocker finding is not returned. | Same file. |
| AC-5 | The contrary-evidence sentence, the verifier invoke instruction and the verifier's instruction are in every carrier the map lists for them. | AC-1 map. |
| AC-6 | `form.py report verdict` and `attest.py --dry-run` name a block without a blocker and a pass with one, and still allow the block. | `tests/test_form.py`, `tests/test_attest.py`. |
| AC-7 | Surfaces: omitted only by a valid section map; kept with a missing or invalid map; kept for an indirect UI consumer (a backend file feeding an untouched screen) without a map; a UI change with seeded screenshots keeps it and the D9 block. | `tests/test_review_bundle.py`. |
| AC-8 | Every protection-map row names an anchor that exists at head; adequacy judged by review and refute. | Anchor script + review + refute. |
| AC-9 | Studies A and B report their own verdict against rules frozen before their runs; Study C's frozen design is accepted in this release and its verdict is due when it runs; no study offsets another. | Study documents. |
| AC-10 | Every existing refute trigger still produces its refute; the refuter writes no severity; the reviewer's severities use the unchanged scenario IDs; `refute_line.py` contract unchanged. | `tests/test_refute_line.py`, `tests/test_dispatch_codex.py`, refute trigger tests. |

## Tasks, in order

- [ ] **T0 · Route manifest and measurement.** Freeze the manifest (section "Route manifest") with its two-way coverage test. Commit `tools/route_words.py`: render the manifest's projects from a `git archive` snapshot of `copier.yml` + `template` (any new source lives under `template/`), build every bundle and prompt on an in-repo fixture under `tests/fixtures/route-words/` (non-UI, indirect UI consumer, UI with seeded screenshots, plan, delta, P..H), count delivered input and transitive reads per row, and pin the previous tag in `tests/fixtures/route-words/baseline.json`.
- [ ] **T1 · First slice: one rule, every review route.** Spike the include and the runtime reader (section 1's list). Write the rule → phase → carrier map. Move `FIRST_ROUND_RULE` + `BLOCK_RULE` with C and the fresh-verifier duty into one rule file, `rules/review-judgment.md`, keeping `DELTA_ROUND_RULE` separate per the map; render it into the first-round bundle preamble, `review_prompt` (code, plan, gate), and the Claude, Antigravity and Copilot review adapters; replace the adapter paraphrases and remove the duplicate checklist re-read. Land AC-1 and AC-5 for this rule and AC-2 for the review rows. This proves single-source rendering into static and runtime carriers before anything else moves. Decide here between include-at-render and the fallback generator.
- [ ] **T2 · B and the pre-submit check.** Return turn inside the supervised invocation with its journal entry, selection and receipt binding (AC-3, AC-4); print the contradiction on the form route (AC-6).
- [ ] **T3 · Phase questions.** One rule file per phase into adapters, `prompt_for` and `workflow.md`; replace the directive paragraphs; protection map rows.
- [ ] **T4 · Trimming.** Surfaces per the section map and reviewer skip (AC-7), one executable example per output route, checklist to questions with extractor markers kept, anecdotes to tests; protection map rows.
- [ ] **T5 · Roles and fix hierarchy.** Refuter rule and reviewer judge rule with all existing triggers (AC-10); fix hierarchy rule and its three users.
- [ ] **T6 · UI dimensions** in the review and self-check questions and the checklist's Surfaces section.
- [ ] **T7 · Corpus and Study A** (below), then Study B. Study C design only.
- [ ] **T8 · Stretch: #558**, only under section 9's condition.
- [ ] **T9 · Package.** Full measurement table old/new, protection map, release notes in English and German, `Changed sections` line.

Targeted tests per task only (the files named in the ACs plus `tests/test_command_adapters.py`, `tests/test_adapters.py`, `tests/test_core_docs.py`); the full suite runs in the release step.

## Activation and measurement

The rebuilt text ships as default text in this release, like the previous wording release, guarded by AC-1 to AC-8 and AC-10. The studies measure the effect; whether a failed study blocks the release is an open owner question.

**Budget.** 160 runs: Study A 48, Study B 48, Study C 24, scoring 40 (A 16, B 16, C 8). Every scored output and every scoring call counts. The pilot's extra allowances (smoke 3, retry 4, repeat 8) are **not** carried over unless they fit: Study A's 48 main runs include no repeats; smoke runs and launcher retries come out of the scoring line's reserve, frozen per study before the first run. Corpus-building and probing sessions are outside the 160 and their count is reported (lead decision).

**Corpus first.** The pilot's 12 cases become the **development set**: the shapes that failed (presence-only assertion missed; block on a clean retry-vs-delivery fix; waived cause raised to blocker; "fixed" variants with real residual defects) are regression cases while the wording is written, and they are never scored for a verdict. Each fixed variant is cleaned by fixing the defects the pilot's scorers reproduced and then probed adversarially (deterministic probes plus one maintainer pass) before any study uses the corpus. Study A uses 12 **new** cases in the same classes, frozen and probed the same way before the first run.

**Study A · review quality** (48). Registered as a **first-answer comparison of the two rendered releases** (the pilot's runner calls the raw prompt and schema; B's return turn is not in it). Two renders (previous tag, this head), first-round Tier 2 code review, one model and effort, sandboxed reviewer, blind two-stage scoring. Hard rules frozen before the run: no newly missed blocker cause; no new block without valid grounds; **no paired transition from a usable to an invalid or missing answer**. Invalid or missing answers never count as a gain; first-attempt validity per arm is published. One token comparison: median output tokens per run of the new arm not above the old arm's median. **B's handoff effect** is measured separately: AC-3/AC-4 replays plus the paired return cases (every MAJOR-only block in A's new arm replayed through the return turn), reported apart from A's verdict.

**Study B · first solution** (48). 12 new tasks × 2 renders × 2 phases. **Unit, frozen:** in each arm the plan phase writes a first plan from the task; the code phase of **both** arms implements the same **shared frozen plan** per task (written and reviewed before the runs), so the code comparison isolates the execute wording. **Plan oracle:** per task a frozen list of decisions, consumers and countercases a correct plan must name. **Code oracle:** hidden tests per task, including the near-input countercase. **Material miss:** a plan missing a frozen decision or countercase whose absence the oracle shows leads to a wrong result; code failing a hidden test of a criterion. Hard rule per phase: no task with a new material miss; direction: fewer tasks with a miss.

**Study C · visual first render, design only** (24). 6 UI tasks × 2 design models (Sol, Astra) × 2 renders; same renderer, content, sizes and time limit per task. **Paired contrasts, frozen:** wording within each model (4 per task: 2 models), model within each wording; no diagonal pairs. **Scoring:** per pair, the blind scorer picks the better render on each of the three dimensions or calls a tie, with a substantiated reason. **Ties** count for neither side; a **missing or unrenderable** output loses its pair on technical and is listed; an incomplete task drops from that contrast with its count published. **Decision rule:** a direction holds with net ≥ 2 pairs from ≥ 2 tasks and no technical or usability loss. The owner ranks the same blind pairs as a separate judgement, reported beside the scorer and never merged; disagreement is published per pair. Runs after this release.

No study compensates another. An incomplete study is inconclusive with its missing runs in the denominator.

## Risks

- **Copier import behaviour** under update and conditional paths. The T1 spike decides; fallback is the generator.
- **Shorter text loses a protection silently.** Protection map, parity route map and the refute pass; the Regression lens of MAINTAINING applies to every touched section.
- **The return turn escapes stop or doubles.** It runs inside the invocation under the same slot and stop; the journal entry prevents a second return after restart; anything unusable keeps the original block.
- **A stated stop looks like an ungrounded block.** The dispatcher does not classify; the return prompt lets the reviewer keep BLOCK on a stated stop (AC-4).
- **Overfitting to the pilot.** Pilot cases are development only; Study A scores new cases.
- **Stricter, wordier reviewer again.** Study A's token rule and the verdict/severity question target the pilot's shape.

## Cut list (first cut first, when a mechanism leaks in review twice)

Only shorter forms that keep the binding item; nothing in the owner's scope is dropped except the stretch item.

1. #558, entirely (stretch).
2. Checklist-to-questions rewrite: keep the checklist text; the removed re-read and format trimming carry the word drop.
3. Include-at-render: a repo-side generator writes the adapters from the rule files, same parity test.
4. B on the supervised route: if the in-invocation return leaks twice, B stays as the shortest form that keeps "once, never auto-pass": the return prompt only on the Codex route, Antigravity attests the original block with the contradiction named in the report.
5. Design quality: the dimension stays as one sentence in the review rule (no checklist rewrite of Surfaces).

Never cut: AC-1, AC-2, AC-10, the protection map, C and the fresh verifier on every route.

## Decisions

(The owner adds decision lines here.)

- Lead 2026-12-15: no separate Tier 2 refuter call beyond the existing triggers in this release.
- Lead 2026-12-15: corpus-building and probing sessions are not counted against the 160 runs; their count is reported.

## Open question for the owner

1. **Does a failed study block the release?** Recommendation: Study A's hard rules gate the review wording (a violation reverts the review rule files to the previous text before release); B and C inform only.

## Review round 1 — answers

Codex Sol plan review (not-ready, R1–R11) and refute (refuted, S1–S7); lead rulings applied.

| Finding | Change | Section |
|---|---|---|
| R1, S6 | Preliminary table relabelled; route manifest from entry points with a two-way test (`agents_md` alone, Codex and Antigravity supervised apart, standalone refuter, warm plan review, P..H, delta, fix, quick); transitive reads counted; module-off vs defaults apart; AC-2 strict where non-zero | Baseline, Route manifest, AC-2, T0 |
| R2 | Fresh-verifier trigger, evidence and scoring in the canonical rule; invoke and verifier instructions pinned | Design 3, AC-5, T1 |
| R3, R4, S2 | Return turn inside the same supervised invocation (record, slot, stop, journal, receipts on the selected answer); no stop classification; prompt allows BLOCK to stand; `pass` listing a blocker or invalid second answer keeps the original block; four named tests | Design 2, AC-3, AC-4, Risks |
| R5, S4 | Path/extension heuristic removed; existing section map only, else reviewer skip on established effects; AC-7 covers indirect consumer and missing/invalid map | Design 7, AC-7 |
| R6, S3 | Rule → phase → final carrier map; extractor markers kept or extractor updated in the same task; built first-round, delta and plan bundles asserted, incl. the dry-run stop; paraphrases in map review | Design 1, AC-1, T1, T4 |
| R7 | One executable example per output route; evidence-producing judgment kept; script checks anchors only; adequacy by review and refute | Design 7, Protection map, AC-8 |
| R8, S1 | All refute triggers carried; refuter without severity, reviewer rates unchanged scenario IDs before `REFUTE`; `refute_line` unchanged; Tier 2 extra call decided by lead; cut list keeps binding items | Design 4, AC-10, T5, Cut list, Decisions |
| S5 | Blocker rubric on all three UI dimensions, D9 veto intact, no MAJOR cap | Design 8 |
| R9, S7 | Study A as first-answer comparison; usable→invalid is a violation; validity published; one token comparison; B measured on paired return cases; allowances reconciled | Activation and measurement |
| R10 | Study B unit (shared frozen plan for the code phase), plan and code oracles, material miss; Study C contrasts, scoring, ties, missing, owner ranking apart; AC-9 for C = frozen design | Activation and measurement, AC-9 |
| R11 | Inventory corrected (Copilot has no verifier instruction; `review_prompt` already imports `FIRST_ROUND_RULE`); body counts labelled; acceptance on T0's counts | Current state, Baseline |
