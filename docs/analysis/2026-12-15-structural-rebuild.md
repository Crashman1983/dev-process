# Structural rebuild · One source per rule, phase questions, first effect measurement

Release plan · 2026-12-15, revised after review rounds 1–3 · **ready for implementation after lead rulings** (round 3 closes plan review; code review, two rounds plus refute, is the safety net) · base: main at the previous release's tag (`c6a9559d`) · status: **plan only**, no implementation, model run or release is authorized by this document · Tier 3 (dispatch and attestation change; gate code)

Route per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung): Codex plan review in a fresh session (cap lifted for one third round, owner; closed by the round-3 lead rulings), refute before the first code round, Codex code review in a fresh session. Claude builds and fixes.

## Goal

Every process rule has exactly one source and is rendered into every route. Each phase asks a few concrete questions instead of long directives. Delivered words drop on every route without losing a protection. The effect is measured for the first time, by studies that each give their own verdict.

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

**Hard acceptance (owner).** Delivered words drop on every route, measured on renders of the previous tag and the new head. No protection is lost; a protection map accounts for every removed or replaced sentence.

## Non-goals

- No duty retirement, threshold or cap change, and no removal of a hold, veto, gate or review. Trimming relocates protection; it retires nothing.
- No JSON review redesign. B's `stop` field went with the return (Return cut); the schema is unchanged. The JSON response draft on `codex/plan-v2.134` is not part of this release.
- No remote worker, publish step, fallback or critical-hold work.
- No new required form, report, session or routine checklist.
- No model-policy change and no default switch of a design model.

## Current state (file:line on the base, paths under `template/`)

1. **Hand-kept copies per command.** `.claude/commands/review.md` (682 words), `.agents/skills/review/SKILL.md` (527) and `.github/prompts/review.prompt.md` (426) paraphrase overlapping rules. Claude says "verify every blocking finding with a fresh subagent … threshold of 80" and the skill says "against the >=80 rubric"; the Copilot prompt has no fresh-subagent instruction. There is no `{% include %}` or macro in the template. The same holds for plan, execute, quick and brainstorm.
2. **Runtime prompts partly restate the adapters.** `prompt_for` (`dispatch.py:2140–2270`) carries the repair duties in the ordinary execute prompt and in the fix-round prompt (`:2239–2249`), and review duties at `:2253–2269`. `review_prompt` already imports `FIRST_ROUND_RULE` (`_dispatch_codex.py:724–731`). It restates field shapes that the schema (`:656–678`) enforces, beside meanings the schema cannot carry.
3. **C does not reach the reviewer.** "The strongest contrary evidence" appears only in `verification-independence.md:256–257`. The rendered code bundle contains "contrary" zero times.
4. **No verdict consistency check.** `_validated` (`_dispatch_codex.py:756–778`) accepts `block` with any non-empty findings list. No script compares verdict and severity.
5. **The reviewer is also the attacker.** At Tier 2, `TIER_TWO_BRIEF` (`make_review_bundle.py:734–744`) makes the review "also the attack". For gate code, the supervised reviewer's own JSON `refute` array becomes the counted `REFUTE` records (`_dispatch_codex.py:774,861,1059`; `tests/test_dispatch_codex.py:883`).
6. **The checklist is delivered twice on review routes.** The bundle inlines `review-checklist.md` (4,455 words), and the adapters tell the reviewer to re-read it (`review.md:10` and siblings).
7. **Stack text where the stack is absent.** Without the opt-in section map (`review-sections.local.json`, `make_review_bundle.py:81,507–554`, fail closed), every code bundle carries "Surfaces" (927 words). The "Required output grammar" is generated and varies with work id, plan-review mode, round and second lens (`:381–441,1457`); it was 716 words on the T2 fixture. Part of it is checked by `form.py`/`attest.py`; part is the executable command sequence.
8. **Anecdotes in rules.** Ten "downstream" rationales sit in `verification-independence.md`, `review-checklist.md`, `refute.md`, `workflow.md.jinja` and `testing.md`, for example `verification-independence.md:227–228`.
9. **Pilot of Study A.** Old vs new release, 48 reviews; method on branch `plan/study-a`, `docs/analysis/2026-12-15-study-a-review-quality.md`. The newer wording made the reviewer stricter and wordier with no recall gain:
   - one frozen blocker cause missed (a presence-only assertion);
   - two blocks without valid grounds (a retry-vs-new-delivery fix; a waived cause raised to blocker);
   - +31 % output tokens and +26 % wall time;
   - five "fixed" variants still had real defects.

None of these shapes is a MAJOR-only block. B is a structural guard. The pilot shapes are handled by wording (C, the waiver question, item 4) and verified by Study A.

## Baseline (preliminary) and route manifest

These are preliminary whitespace counts on the previous tag (copier defaults with Claude; all modules with Claude + Antigravity; Copilot; two synthetic Tier 2 fixtures). They are **not** the acceptance reference; the measured values of the shipped tree are in Fallback (Study A).

| Route | Delivered | Re-reads |
|---|---:|---:|
| Code review T2: Claude dispatched / Antigravity skill / Copilot | 7,657 / 7,655 / 7,397 | 5,735 |
| Code review, delta round, Claude | 7,757 | 5,735 |
| Code review T2, supervised prompt + bundle | 6,638 | not counted |
| Code review, gate code, supervised | 6,661 | 2,200 |
| Plan review: Claude / supervised | 4,635 / 3,566 | 7,935 / 2,200 |
| Brainstorm, Claude / Antigravity / Copilot | 882 / 773 / 601 | – |
| Plan, Claude / Antigravity / Copilot | 1,424 / 1,174 / 766 | – |
| Execute, Claude / Antigravity / Copilot; fix round, Claude | 1,230 / 1,145 / 709; 1,243 | 1,280 |
| Quick, Claude / Antigravity / Copilot | 890 / 845 / 565 | – |

Targets (aims only): review −30 %, plan review and refuter −25 %, other routes −20 %.

**T0 manifest (binding for AC-2).**
- **Where rows come from.** One row per entry point, seeded from two sources.
  - Shipped invocation instructions: the native adapters per harness; bundle-only Claude (tools off, the bundle is the whole input); manual Codex; opencode and chat as `verification-independence.md` documents them; the `agents_md` document entry via `AGENTS.md` and the process docs it names.
  - Every `prompt_for` branch and supervised Codex and Antigravity, separately for code, plan and gate code. Also the standalone refuter (code, plan, gate-fix re-refute), warm Tier 2 plan review, and the first-round, delta, P..H and plan bundles.
- **Coverage test.** It runs in both directions: every entry point has a row, and every row has an entry point.
- **What a row counts.** Per **model call**: the complete input (including replayed context and any schema retry; the B return call went with the Return cut) plus every required read reached through any pointer. A route's value is the sum over its calls. Deduplication happens only for pointers that resolve to the same delivery within one call. A new pointer counts its target. The documented P..H report-and-attest flow (`--base`/`--head`, no bundle) is its own row.
- **Separate rows.** Rows are split wherever bytes or read obligations differ. Module-off and copier defaults are separate projects.
- **Return turn** *(cut with the return; Return cut).* For each supervised harness, the same schema-valid, MAJOR-only first answer is replayed on both tags, with and without a schema retry. The complete new invocation (all calls) is compared with the old invocation, which ended after the block.
- **AC-2.** Delivered words and reads must be strictly lower than on the previous tag wherever they are non-zero. Equality is allowed only at zero reads. No row offsets another.

## Design

### 1 · One source per rule

- **Source.** Each rule or phase has one short Markdown file under `template/docs/process/rules/`.
  - The review rule is split into two files. `review-first-round.md` holds the round-1 order. `review-judgment.md` holds the blocker rubric, C and the fresh-verifier duty (Fallback (Study A): the rubric is the previous release's `BLOCK_RULE`; the verifier stays the previous release's, in `verification-independence.md` and the adapters).
- **Rendering.**
  - Adapters become `.jinja` and `{% include %}` the files. Copier's loader root is the repository root.
  - Runtime builders read the same files through one small reader. `FIRST_ROUND_RULE`, `BLOCK_RULE`, `DELTA_ROUND_RULE` and `TIER_TWO_BRIEF` become reads.
  - Owner documents include or link the rule and keep only rationale.
  - Project changes stay in the existing `.local` overlays.
- **Authority.**
  - The reader resolves files from its own module path, which is the controller's installed checkout. It never reads from the reviewed worktree or the working directory. So the supervised outer prompt stays anchored to the controller, as `FIRST_ROUND_RULE` is today.
  - `docs/process/rules/` joins the gate-path inventory (`check_review.py:750`), so changes to rules get review and refute.
  - A missing or mismatched rule file after an update fails closed, with a message.
- **Placement, fixed independent of the test map.**

| Input | First-round order | Judgment (rubric + C; verifier: the previous release's texts, Fallback (Study A)) | Other |
|---|---|---|---|
| First-round code bundle | yes | yes | Tier 2: refuter rule |
| Plan bundle | yes | yes | plan brief |
| Plan delta bundle (`--plan-review --since`) | no | yes | delta rule + every applicable plan stop |
| Delta bundle | **no** | yes | delta rule |
| P..H bundle | no | yes | post-pass rule |
| Return continuation | no | no (no prompt replay; lead ruling, T2) | *cut (Return cut)*: no return call; a MAJOR-only block takes the next normal round |

- **Trusted carrier.** These rows describe **bundle-only** reviews. For a **supervised** review, the tier-stop and judgment rules (and the refuter rule at Tier 2) are carried in the trusted outer prompt; the bundle is built without them and is evidence only. One delivery per invocation.
- **Parity, by machine.**
  - One test builds the real first-round, delta, P..H, plan and plan-delta (`--plan-review --since`) bundles, the prompts and the adapters. It asserts the placement table and the **carrier**: on supervised routes the rules sit in the trusted outer prompt and not in the bundle; on bundle-only routes in the bundle; each delivered once.
  - It also asserts that no rule sentence exists outside `rules/` in template source.
  - The plan-bundle extractor (`make_review_bundle.py:557–609`) keeps its markers, or the extractor is updated in the same commit. The plan bundle still carries every plan-review stop, including the fresh-worktree dry run (`review-checklist.md:120–124`).
- **Spike in T1.** Includes under conditional directories, the adapter suffix change on `copier update`, braces in rule text, and Windows paths. The fallback is a repo-side generator with the same tests.

### 2 · B: a MAJOR-only block goes back once

*Cut by the owner on 2026-12-16 (see Return cut): a MAJOR-only block takes the next normal round. The rest of this section is the history of the cut mechanism.*

- **Schema.** Add one field, `stop`: `none`, `tier-mismatch`, `veto` or `other`. It is required, with `none` as the value, where the strict schema needs every property.
- **Trigger.** The first answer must meet all of these:
  - valid, with verdict `block`;
  - its highest finding severity is MAJOR;
  - `stop` is `none`;
  - the existing D9 veto reader (`ui_evidence.py`, the one handoff and the D8 arm use, with live acceptance active where the project has it) finds no veto in the answer. A malformed or reasonless block, such as a bare `Usability: usable` line, counts as a veto as it does today.

  Anything else stands as answered. This includes a stated stop, a D9 veto, and a block whose findings are all MINOR or NIT (as today).
- **Same reviewer.** Same provider and model, for Codex and Antigravity alike. The return is a new call. Its input is a provider-neutral continuation:
  - the original prompt and bundle path;
  - the first answer;
  - "Your verdict is BLOCK but your highest finding is MAJOR (<titles>). Keep BLOCK and state the ground (rate it blocker with input, path and wrong outcome, or set `stop`), or return PASS and keep the majors as residuals."
- **Mechanics.**
  - The return runs inside the same supervised invocation: same record, slot, stop path and deadline (the time that remains).
  - The first usable block is persisted, with its digest, before result storage is reused.
  - The return is journalled before launch. Restart never launches it twice.
  - The existing one schema retry applies inside each turn. There is never a second return.
- **Outcomes.**

| Event | Result |
|---|---|
| Second answer valid: `block` | attested as block |
| Second answer valid: `pass` with no blocker, no `stop`, no veto (same reader), and accepted by the existing handoff validation and the attest dry run | attested as pass |
| Second answer `pass` that lists a blocker or sets `stop`, or that handoff validation or the attest dry run would refuse (unattestable) | unusable: saved original block to normal handoff |
| Second answer carries a veto | original block selected; the veto is kept in the attested report |
| Return invalid, missing or timed out, with no explicit stop | original block to normal handoff |
| Explicit `dispatch.py stop` during the return | invocation stays interrupted; both answers kept as evidence; **no attestation** (today's no-handoff outcome) |

- The exit receipt and digest bind to the selected answer. The form route is not returned; item 4 names the contradiction there.
- **Schema versions.** Every result is validated against the invocation's stored schema. B and `stop` apply only to invocations launched with the new schema. A completed receipt from the previous release is handed off unchanged after an update.

### 3 · C and the fresh verifier

`review-judgment.md` carries:
- "Weigh each blocker against the strongest contrary evidence (a test, a guard, the plan's scope or waiver); block only if it still holds." It is phrased as a weighing, so it asks for no new output.
- The existing verification duty (`verification-independence.md:247–261`): a fresh process checks each blocking finding against the bundle, weighs the contrary evidence, and scores 0/25/50/75/100; a finding blocks at 80.

Both the reviewer's instruction to invoke the verifier and the verifier's own instruction are pinned on every route that requires the step today. (Superseded: the fallback removes the new verifier instruction and keeps the previous release's verifier texts on their routes; see Fallback (Study A).) C is paid for on the same route by removing the duplicate checklist re-read.

### 4 · Roles and the pre-submit check

- **Refuter.** Reports scenarios (input, path, observed result) without severity.
- **Reviewer.** Weighs them and assigns severity to the unchanged scenario IDs.
- **Counted record.** The countable input is a rendered, rated file built from the independent refuter report plus the reviewer's rating per scenario ID (severity, origin; PATTERN kept). The original report is kept beside it. The rated file feeds the unchanged `refute_line.py` writer and the existing plan record, on the supervised and the form paths alike. Skip authority is unchanged.
- **Independent evidence.** Wherever a separate refute is required (supervised, form, manual and native routes), its scenarios come from the separate refuter invocation's report file. This covers Tier 3, gate code at any tier, Tier 2 data loss or concurrency, and a fix touching gate code (`refute.md:17–28`). The supervised reviewer's JSON `refute` array alone no longer satisfies that requirement. The single-family and Tier 3 plan-record rules are unchanged.
- **Tier 2 without a trigger.** One call (lead decision). The attack questions become the refuter rule, which the Tier 2 review prompt includes in order: attack, then judge.
- **Pre-submit check.** The last review question: "Does your verdict match your severities and stops?" (The question is superseded by Fallback (Study A); the machine check below stays.) On the form route, `form.py report verdict` and `attest.py --dry-run` print any mismatch. They never refuse a block.

### 5 · Phase questions

One rule file per phase, rendered into its adapter, dispatch prompt and `workflow.md` section. The questions replace directive paragraphs; commands, grammar and stops stay. This is a draft:

| Phase | Questions |
|---|---|
| Brainstorm | Who uses it, and what do they see when it works? Which two designs are viable, at what cost? What is out of scope? |
| Plan | What must a user observe per criterion? Which nearby input must behave differently? Who else reads or writes it (search and hits)? Which test goes red if it breaks? Which step cannot be undone? |
| Implement | Does each new test fail first? Where else does the cause live? What did you not run? |
| Self-check | Which criterion has no test that goes red? What did you assume without reading? *If the change has a UI surface (the existing applicability condition):* what does your first render show against the intent, and what did you improve? |
| Review | What does the change promise? Which input breaks it (input, path, wrong outcome)? What is the strongest evidence that it holds? Did the plan waive it? Do verdict, severities and stops match? |
| Repair | Which effect first differs before and after the repair? Where else does the cause live? Which test proves the class? Which level of the fix hierarchy applies? |

The Repair questions serve both the ordinary execute prompt and the fix-round prompt, which share the repair text today. Headless projects get no render question, render duty or waiver.

### 6 · Fix hierarchy

One rule file, used by Repair, the Debug section (`workflow.md.jinja:139`) and MAINTAINING.md. The order:
1. Remove the cause in the product.
2. Else a test.
3. Else a machine check.
4. Else replace an instruction.
5. A new rule last.

The third-fix trigger (invariant record with its table test) stays. A plan that adds a rule sentence says why levels 1–4 do not apply; the plan review asks. No gate.

### 7 · Trimming

- **Anecdotes become tests.** Each rationale becomes the name or docstring of the test that holds the protection. Where no test exists, the anecdote stays.
- **Surfaces.** Only the existing section map omits it. Otherwise it ships, and the review rule lets the reviewer skip it in one line when the change's effects establish that no UI surface is touched. UI discovery and the D8 hint stay as they are.
- **Format text.** Each output route keeps one compact, executable example (form commands, dry run then commit, the second-lens round argument; one JSON example). It also keeps the judgment needed to produce the evidence (AC lines, `UX`/`SCREEN`/`DELTA`/`Usability`). Prose that only restates checks the scripts already make goes.
- **Checklist to questions.** The extractor markers are kept (section 1).

### 8 · UI in three dimensions

- **Technical:** renders, no clipped text at the stress size, accessible names; machine-checked where a check exists.
- **Usability:** the six D9 keys and their veto, unchanged.
- **Design quality:** hierarchy, spacing, grouping and typography against the intent or reference. No new key or grammar line.
- The existing blocker rubric applies to all three dimensions, with no MAJOR cap. The first-render question applies only under UI applicability (section 5).

### 9 · #558 (stretch)

It depends on the fenced publish step, which is not on main. It ships only if that step lands and items 1–8 are green. Otherwise it moves out unchanged.

## Protection map

**Method.** One row per removed, moved or reworded sentence, with these columns:
- old `file:line`;
- opening words;
- the protected failure and its source (`git log -L`, incident);
- where the protection lives now (test, check, or text at `file:line` in the final carrier), reaching the same reader.

Rules:
- A row with no location stops the removal.
- A script checks anchors only.
- Adequacy is judged by the reviews and the refute: the original failure, equivalent enforcement, the same reader, and paraphrases.
- At code review, the map is reconciled against every rule-bearing section the diff changes, including Python prompt sentences and adapter stops, so an unmapped deletion is found.
- Each deletion row also names its **entry point, applicability condition and final reader**, which omitted sections are inapplicable there, and where each remaining duty lands.

**Affected protections, named now.**

| Planned deletion or replacement | Protection | Where it stays |
|---|---|---|
| Adapter "re-read `review-checklist.md`" | Reviewer judges against the checklist (#223 consumers, #225 effect proof) | Checklist inlined in every bundle; parity test |
| Adapter block-verification paraphrases | Fresh verifier, threshold 80 | kept in the adapters as the previous release had them (Fallback (Study A): the previous release's verifier texts on the previous release's routes; the candidate's new verifier instruction is removed; `test_rule_parity.py::test_study_a_fallback_routes_carry_v2_133_1_verifier_text_c_and_no_new_verifier`) |
| `FIRST_ROUND_RULE`/`BLOCK_RULE`/`DELTA_ROUND_RULE` Python text | Tier stop, all blockers named, delta escalation once | Rule files, placement table, AC-1 |
| `TIER_TWO_BRIEF` in the reviewer preamble | OWNER, FAIL-OPEN, EDGE, EVIDENCE attack at Tier 2 | `rules/review-refuter.md` in every Tier 2 code bundle, the supervised bundle included (Placement fix); the supervised plan bundle keeps the previous release's attack (Supervised input = previous release); separate refuter where triggered |
| Reviewer-JSON `refute` as counted evidence | Independent refute | Refuter invocation's report; AC-10 |
| Surfaces prose and output-grammar prose | UI floor; report and attest sequence | Surfaces: the previous release's text, omitted only by a valid section map (the one-line skip is reverted, Supervised input = previous release); output grammar: one executable example per bundle-only route, the previous release's full section in the supervised bundle; `form.py`/`attest.py` |
| Codex prompt field restatements | Valid JSON | not removed: `review_prompt` is the previous release's sentence (Supervised input = previous release); the schema enforces shapes |
| Execute and fix repair paragraphs | ROOT-CAUSE, sibling sites, REPLAN, differential test (#480) | Repair questions + existing record commands in the prompt |
| "Downstream" anecdotes | Recurrence of the named incident | Named regression test, else text kept; the checklist's anecdotes stay (Supervised input = previous release) |

**T1 rows** (old `file:line` on the base; entry point → final reader; inapplicable sections: none unless named).

| Old `file:line` | Opening words | Protected failure | Where it lives now |
|---|---|---|---|
| `make_review_bundle.py:746–747` | `FIRST_ROUND_RULE` "Follow the review route" | tier stop, all blockers named | `rules/review-first-round.md`; bundle-only: first-round and plan bundles; supervised: `review_prompt` (controller read) and the supervised bundle, as in the previous release (Placement fix); `test_rule_parity.py` |
| `make_review_bundle.py:748–755` | `BLOCK_RULE` "**BLOCKER** is a regression" | rubric, 80 threshold | `rules/review-judgment.md` v2 = `BLOCK_RULE` word for word plus C; every bundle-only bundle; the supervised bundle reads the first paragraph only, without C (Supervised input = previous release); AC-1, AC-5; `test_supervised_input.py::test_the_supervised_input_equals_the_previous_release` |
| `_dispatch_codex.py:725–731` | "from make_review_bundle import FIRST_ROUND_RULE" | supervised tier stop | `process_rules` read from the controller checkout; AC-11 tests |
| `verification-independence.md:223–225` | "This paragraph owns the rule … Round 1" | round-1 order | link to `rules/review-first-round.md` (same reader: bundle or outer prompt) |
| `verification-independence.md:247–261` | "**BLOCKER** is a regression" … "a fresh process weighs it" | rubric, verifier, scale | rubric: link to `rules/review-judgment.md`; the verifier paragraph with its scale stays in the section word for word (Fallback (Study A): the previous release's verifier texts on the previous release's routes; the candidate's new verifier instruction is removed; `test_rule_parity.py::test_study_a_fallback_routes_carry_v2_133_1_verifier_text_c_and_no_new_verifier`) |
| `verification-independence.md:264–268` | "a finding outside that list" | static-guard closed list | stays in the section word for word; `BLOCK_RULE` points to it (Fallback (Study A)) |
| `review-checklist.md:254–258` | "For a **static or structural guard**" | same | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte; the bullet stands where it stood |
| `review-checklist.md:99–100, 111–113, 117–119, 251–252` | pointers to "What blocks" | severity of those findings | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte: the pointers to "What blocks" stand |
| `.claude/commands/review.md:10`, `.agents/skills/review/SKILL.md:10` | "Re-read … `review-checklist.md`" | reviewer judges against the checklist | inlined in every bundle (adapter names it) |
| `.claude/commands/review.md:15`, `SKILL.md:15` | "verify every blocking finding with a fresh subagent" | fresh verifier at 80 | the same sentence, word for word (Fallback (Study A): the previous release's verifier texts on the previous release's routes; the candidate's new verifier instruction is removed; `test_rule_parity.py::test_study_a_fallback_routes_carry_v2_133_1_verifier_text_c_and_no_new_verifier`) |
| `review.prompt.md:12–13` | "working through `review-checklist.md`" | same | the prompt now builds the bundle that inlines it |
| `review.prompt.md:32` | "Use [What blocks …] to score findings and apply the round caps" | scale; round caps | the same sentence, word for word (Fallback (Study A): the previous release's verifier texts on the previous release's routes; the candidate's new verifier instruction is removed; `test_rule_parity.py::test_study_a_fallback_routes_carry_v2_133_1_verifier_text_c_and_no_new_verifier`) |
| `make_review_bundle.py:752–754` | "A measured old/new difference scores 100: the scorer may refute the measurement, never lower the score" | a scorer talking a measured regression down | the same sentence in `rules/review-judgment.md` v2 (Fallback (Study A)); `test_review_bundle.py` |
| `.claude/commands/review.md:10`, `SKILL.md:10` (P..H, no bundle) | "Re-read … `review-checklist.md`" | the post-pass reviewer has no bundle | the same sentence: without a bundle (P..H) read the checklist and `rules/review-judgment.md`; `test_rule_parity.py` |
| `make_review_bundle.py:1168–1169` (plan bundles) | `TIER_TWO_BRIEF` at Tier 2 | attack before judging | bundle-only plan bundles: `PLAN_BRIEF` (refute.md, "Refuting a plan"); the supervised plan bundle keeps the previous release's Tier 2 attack (Supervised input = previous release); code bundles unchanged; `test_rule_parity.py::test_t5_the_tier_two_refuter_rule_rides_its_carrier_once` |

**T3 rows** (old `file:line` on the T1 base; entry point → final reader; applies always unless a condition is named; inapplicable sections: none unless named). `cc` = `.claude/commands/`, `agy` = `.agents/skills/<phase>/SKILL.md`, `cp` = `.github/prompts/`. Each rule lands in the adapter by include (`inc`) or as a read (`read`), as `test_phase_rules.py::CARRIES` pins.

| Old `file:line` | Opening words | Protected failure | Where it lives now |
|---|---|---|---|
| `dispatch.py:2245–2252` (execute and fix-round prompt) | "review round: per blocker compare the first differing effect" | ROOT-CAUSE, sibling sites, class + differential test (#480), 300-line/6-finding steps, REPLAN, rebuild needs plan review, attest dry-run | `rules/phase-repair.md`, read from the controller checkout by `process_rules.flat` into the same prompt (dispatched execute → worker); a missing or mismatched file stops the start (rc 3, message); `test_phase_rules.py::test_the_execute_and_fix_prompts_read_the_repair_rule_from_the_controller`, `::test_a_missing_repair_rule_stops_the_start_with_a_message` |
| `dispatch.py:2228–2230` (quick prompt) | "before the first edit state the mini-contract — goal, touched files, risk" | quick scope stated before editing | "answer /quick's questions" (dispatched quick → worker, who runs `/quick`, which carries `rules/phase-quick.md` incl. the risk); root-cause and escalation sentences kept |
| `workflow.md.jinja:75` | "**Fixing a review round.** Downstream, almost half" | same as the prompt row (interactive repair) | pointer to `rules/phase-repair.md` for each blocker (reader: anyone reading Execute); the downstream rationale and numbers kept in the paragraph |
| `workflow.md.jinja:116` | "State goal, touched files, and risk before editing — the change as one observable sentence" | quick contract; untrusted input → sink; duplicate vs. owner (light pass) | `rules/phase-quick.md` (sentence, files, risk, terminal data state, sink, owner) + `rules/phase-self-check.md` before finishing; "not one sentence → not quick" kept; news, escalation and UI usability kept |
| `workflow.md.jinja:27` | "Prefer questions over guessing … ask them in rounds" | guessing intent; one-at-a-time questions; asking facts the environment holds | `rules/phase-brainstorm.md` (look facts up; numbered rounds with recommendation); grilling attribution, tree, subagent lookup and end condition kept in the paragraph |
| `workflow.md.jinja:41` | "A Tier 2+ plan states what it relies on … or tags it `[assumption]`" | unsourced plan facts | `rules/phase-plan.md` ("Where did you read each fact … `file:line`, else `[assumption]`"); source kinds, API contract, peer-message rule and review severity kept |
| `workflow.md.jinja:73` | "Start with the task's files." | — (pointer added) | same sentence now points to `phase-implement` and `phase-self-check` |
| `cc/execute.md:9`, `agy` execute `:13` | "Write (the) failing test first … verify green" | test-first, green before commit | `rules/phase-implement.md` included ("Does each new test fail first? … What did you not run?"); failure-catalog classes and atomic commit kept (Antigravity: a read of the same file since code review r1) |
| `cc/execute.md:10`, `agy` execute `:14` | Delegation bullet | subagent packet, model policy, never commit | reworded, every duty kept (`test_command_adapters.py`) |
| `cc/execute.md:12`, `agy` execute `:15` (fix half) | "per blocker, identify sibling sites" / "write a class test across sibling sites" | as the prompt row (interactive `/execute`) | `read` of `rules/phase-repair.md` (`ROOT-CAUSE`, `REPLAN` named); knowledge-gap sentence kept |
| `cc/execute.md:12` | "so it rides the fix commit" | ROOT-CAUSE line in the fix commit | `red_evidence.py` writes the line; `attest.py --dry-run` in the repair rule names a missing record |
| `cc/execute.md:14–17`, `agy` execute `:17` | "Before `report.py pushed`" list | consumer inventory, real entry point, gate green | same bullet, self-check rule included first; all three duties kept |
| `agy` execute `:16` | "**UI changes (DoD D8):** a change to what counts as UI" | UI evidence before the merge push | folded into the "Before pushed" bullet after the self-check's UI condition ("That change owes …"); headless: the condition does not apply, no waiver asked; `::test_the_first_render_question_sits_under_the_ui_condition` |
| `cc/execute.md:21`, `cc/plan.md.jinja:46`, `agy` execute `:21` | "For a `blocked` report, supply a non-empty `--note` and one `--class`" | empty or unclassed blocked report | folded into the bullet that writes `report.py blocked` ("classes: … ; never an empty note"); `report.py` still refuses (Antigravity execute since code review r1: the class list stays, the empty-note refusal is `report.py`'s) |
| `cc/plan.md.jinja:14` | "Disjoint files are necessary, not sufficient." | `[P]` on disjoint files with an open contract | the next sentence: `[P]` only with disjoint files *and* a fixed shared contract |
| `cc/plan.md.jinja:16` | "cite every code/contract fact (`file:line` or `[assumption]`)" | unsourced plan facts | `rules/phase-plan.md` included; peer-message sentence kept |
| `cc/plan.md.jinja:20` | "every writer and reader of the state" | a missed consumer of a state machine | `rules/phase-plan.md` "Who else reads or writes what you change?"; `plan-structure` still enforces the Invariant line |
| `cc/plan.md.jinja:22–33` | fenced `ui-check:` example | 9 axes named | inline list of the nine axis names in the same bullet; `check_ui.py` enforces |
| `cp/plan.prompt.md.jinja:19–20` | "and checks every signature it cites against the code" | unchecked cited signatures | workflow Plan section the prompt reads → `rules/phase-plan.md` (`file:line` per fact) |
| `cc/brainstorm.md.jinja:12–17, 35–38` | "clarify in rounds" / "Ask your questions in rounds … summarize assumptions, name trade-offs" | guessing; unstated assumptions; one design | `rules/phase-brainstorm.md` included (two viable designs at what cost; out of scope; numbered rounds); markers and approval stops kept |
| `cc/brainstorm.md.jinja:20–22` | "the human's influence window is the spec/design stage" | — (rationale) | the issue duty and the gate kept; rationale stays in `workflow.md` |
| `cc/brainstorm.md.jinja:43–46` | "**An open approach is a spike first.**" | design settled without trying | compressed in place; spike section of `workflow.md` named |
| `agy` brainstorm `:9, 12–13` | "Ask clarifying questions first; never jump to code" / "record key trade-offs" | guessing; code before approval | `read` of `rules/phase-brainstorm.md`; "approval before planning or code" kept |
| `cp/brainstorm.prompt.md.jinja:8–9, 13–14` | "Ask in rounds" / "summarize assumptions, name trade-offs" | same | the prompt reads `workflow.md` (Brainstorm), which points to the rule |
| `cp/execute.prompt.md:8–9, 12–13` | "a long build compacts" / "Per task: failing test, see red" | kernel re-read; test-first | re-read kept (rationale dropped, stays in `workflow.md`); `workflow.md` (Execute) → `rules/phase-implement.md`; atomic commit kept |
| `cp/quick.prompt.md:6–7`, `agy` quick `:9` | "State goal, touched files, and risk before editing" | quick contract | `workflow.md` (Quick) / `read` of `rules/phase-quick.md`; Tier 1 test kept |
| `workflow.md.jinja:27, 41, 43, 45` | "one well-prepared round early is cheaper"; "Put a source location or the result of an existing command"; "checks every signature it cites against the code" | rationale; unsourced facts; unchecked signatures | rationale dropped (no duty); `rules/phase-plan.md` (`file:line` per fact), which the Plan section points to |
| `cc/quick.md:6–14` | "you need not read the whole `workflow.md` or `review-checklist.md`" … "the two checklist questions" | quick contract and light pass | `rules/phase-quick.md` included; light pass → `read` of `rules/phase-self-check.md`. The removed "need not read" sentence had counted as a read of both files (see Decisions) |
| `review-judgment.md` (T1) | — (added) | a verdict that contradicts its own severities (§4) | *cut* (Fallback (Study A)): the pre-submit question never ships; the machine check stays: `form.py report verdict` and `attest.py --dry-run` name a mismatch (`test_form.py`, `test_attest.py`), and the handoff refuses a supervised PASS that lists a blocker (`dc` `_validated`) |

**T4 rows** (old `file:line` on the T3 base; entry point → final reader; applies always unless a condition is named; inapplicable sections: none unless named). `mrb` = `make_review_bundle.py`, `rc` = `review-checklist.md`, `ov` = `overlays.md`; `cc`, `agy`, `cp` as in the T3 rows. "Bundle-only" = the bundle a review adapter builds, bundle-only dispatches and warm plan review; "supervised" = Codex and Antigravity supervised review.

| Old `file:line` | Opening words | Protected failure | Where it lives now |
|---|---|---|---|
| `mrb:419–421` | "Attest writes a REVIEW record with these fields" | a hand-typed REVIEW line | `attest.py` writes the line; the grammar keeps the two attest commands (bundle-only → reviewer); `test_review_bundle.py::test_t4_the_output_grammar_is_one_compact_executable_example` |
| `mrb:423, 427` | "Create the report from this bundle's pinned range" / "Write findings and observations above `## Acceptance`" | report off the pinned range; prose below the acceptance trace | one sentence before the `form.py report new` example (bundle-only → reviewer); `test_review_bundle.py::test_form_review_instructions_keep_prose_above_acceptance_and_keep_delta_route` unchanged |
| `mrb:410–418` | "One line per acceptance criterion" … "Ask of each named test" | missing AC trace (#225); a test that cannot go red | one sentence + the `form.py evidence add` example (`evidence set`, `--struck`, `--unproven` kept) + the stub/mock question as one sentence (always in the grammar; also in `rc` "Full acceptance trace", which a section map may omit); `attest.py` refuses a pass without the trace |
| `mrb:429–439` | "Record the verdict … Probe those bytes … Apply the fixes the probe names" | committing before the dry run accepts | one sentence: verdict, probe, fix and rerun, commit with the same arguments; commands in order (`::test_bundle_prints_probe_after_verdict`) |
| `mrb:441–443` | "Attest takes the reviewed range from the `REVIEW_ARTIFACT` line" | a typed `base=… head=…`; code after head | same duty, one sentence ("do NOT type `base=… head=…`"; "code committed after that head is unreviewed") |
| `mrb:445, 450` | "`verdict`: one of" / "`tier`/`round`: integers" | malformed attest arguments | `attest.py` argument checks (machine; the form verdict command shows `pass` or `block`) |
| `mrb:446–453` | "`independence`: comma-joined tokens" / "`model`: your own model's id" | a dishonest independence claim; a relation in place of the model id | one sentence, tokens still imported from the gate |
| `mrb:458–479` | "`gate`: could a linter …" / "`origin`" / "`kind`" / "`class`" / "`at`" | meanings of the FINDING fields; `class`/`at` on blockers and majors (#297) | one paragraph, every meaning kept; `gate` points to `rc` "Each finding, once" (same bundle) for the rationale; `::test_a_measured_regression_scores_100_and_class_is_asked_of_blockers` |
| `mrb:394–395` | "The writer records `round: N` … so findings count toward the round" | the report's round header | same instruction without the rationale; `::test_the_bundle_asks_for_the_round_attest_will_write` |
| `mrb:1140, 1457–1465` (supervised, `--evidence-only`) | "a verdict plus findings in the exact grammar at the end" / the output grammar section | report and attest commands: none on this route (the reviewer answers JSON and must not run `form.py`/`attest.py`; the handoff writes the report and attests). Judgment the section also carried: AC trace per criterion, the stub question, cite evidence, no pass beside a blocker, `class`/`at` meanings | *reverted* (Placement fix, Supervised input = previous release): `--evidence-only` became `--supervised`, whose bundle carries the previous release's full "Required output grammar" section (stub question, AC trace, field meanings) and whose prompt carries the previous release's inline grammar sentence; the handoff's attest refuses a pass without the trace. `test_supervised_input.py::test_the_supervised_input_equals_the_previous_release`, `test_rule_parity.py::test_supervised_input_the_codex_review_input_is_v2_133_1` |
| `_dispatch_codex.py:834–838` | "Answer only with JSON in the given schema: `verdict` pass\|block; `findings` with sev, action …" | invalid JSON; wrong `origin` | *reverted* (Placement fix, Supervised input = previous release): the previous release's sentence stands; the schema enforces values and shapes (`_validated`). `test_rule_parity.py::test_supervised_input_the_codex_review_input_is_v2_133_1` |
| `rc:77–85` | "**Full acceptance trace.** Use `form.py report new`" … "Downstream, four of six missed majors" | as `mrb:410–418` | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte: the paragraph and its anecdote stand; the anecdote is also the docstring of `test_attest_evidence.py::test_a_criterion_the_plan_names_anywhere_needs_its_line` |
| `rc:319–322` | "For any change with a UI surface. These are the defects that ship when nobody opens the page" | — (rationale); Surfaces judged where no UI is touched | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte: the rationale stands and there is no one-line skip; omission only with a valid section map; `test_review_bundle.py::test_ac7_without_a_map_an_indirect_ui_consumer_keeps_surfaces`, `::test_ac7_a_ui_change_with_screenshots_keeps_surfaces_and_the_d9_block` |
| `rc:349–351` | "(the harness rendered the wrong thing — observed: desktop renders under mobile names)" | a byte-identical pair taken as evidence | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte: the anecdote stands; the VOID check in `ui_evidence.py`; `test_ui_evidence.py::test_void_findings_identical_pair_invisible_and_shared_blob_void` |
| `ov:3–7` | "The template owns its docs and commands … owns a merge conflict on every update" | — (rationale) | two sentences: an update replaces, an overlay keeps the project's word apart and shows a mismatch (reader: every adapter's overlay pointer) |
| `ov:51–62` | "Anchor the narrowest heading" / "A section starts at a heading a reader of the rendered doc sees" | an anchor that is always red; a heading the gate does not read | narrowest-anchor duty kept; heading rule by `markdown_read.py` and the `overlays` gate (red on an ambiguous file), named in one sentence; `test_overlays.py` |
| `ov:78–80` | "it neither checks nor stamps the old file, and the session rehydration does not load it" | a retired overlay silently dropped | the gate's red with the `git mv` (kept); the rest is what the gate and `rehydrate.py` do: `test_overlays.py::test_a_leftover_steward_overlay_is_named_not_silently_dropped` (no stamp, no rehydration load), `test_core_docs.py::test_review_findings_v2118_docs` |
| `ov:84–86` | "Honest boundary: the gate sees that anchored text changed" | taking a green gate for compatibility | one sentence, same meaning |
| `cc/commit.md:9–10` | "(merge routes: `docs/process/commits.md`)" | merge route unknown | the adapter's own "Read `docs/process/commits.md`" two lines above |
| `agy` commit `:3` | "description: Stage and create" | staging only the change's files | body: "stage only files belonging to this logical change" |
| `cp/commit.prompt.md:6` | "One logical change per commit," | mixed commits | "Create one atomic conventional commit" (same sentence, same file) |
| `cc/debug.md:5–6` | "Read `docs/process/workflow.md` (Debug)." | Debug method unread | "Then follow the method in `docs/process/workflow.md` (Debug)" later in the same command |
| `agy` debug `:3` | "description: … from root cause before patching" | patching before the cause | body: "trace the root cause … before changing anything" |
| `cp/debug.prompt.md:6–7` | "Read `docs/process/workflow.md` (Debug) and follow its method" | Debug method unread | "follow the method of `docs/process/workflow.md` (Debug)" (same pointer) |
| `cc/finish.md:5` | "Without a train, this command is the merge tail:" | — (duplicate) | the next paragraph: "Without a train, run the whole tail at once" |
| `agy` finish `:9` | "through `uv run scripts/process/finish.py`" | — (duplicate) | the first bullet runs the same command |
| `cc/report.md:36`, `agy` report `:18` | "For a `blocked` report, supply a non-empty `--note` and one `--class`" | empty or unclassed blocked report | folded into the sentence that sends `blocked` (`cc/report.md:22`, `agy` report `:16`); `report.py` still refuses |
| `cc/prime.md:13–14`, `cp/prime.prompt.md:9–10` | "— a break or compaction may have dropped the always-on rules" | — (rationale) | the re-read duty kept; the rationale is the command's own first line ("after a break") |
| `agy` prime `:11` | "cheaply" | — | — (one word, no duty) |
| `cc/tower.md:5` | "because Claude Code ships a built-in pull-request watcher …, which shadows a project command" | a project `/steward` that never loads | shorter parenthetical; the rationale is the docstring of `test_core_docs.py::test_steward_starts_as_tower_in_claude_and_antigravity` |
| `agy` tower `:14` | ", never on quiet ticks" | announcing on quiet ticks | item 5 of the same skill: "Stay quiet on empty monitoring ticks" |

**T6 rows** (old `file:line` on the T4 base; entry point: every carrier of the checklist's Surfaces section — bundle-only bundles, the supervised evidence bundle and the P..H read — → reviewer, unless named; Surfaces omitted only by a valid section map, as T4 left it). `rc`, `dod` = `definition-of-ready-and-done.md`.

| Old `file:line` | Opening words | Protected failure | Where it lives now |
|---|---|---|---|
| `rc:317–320` | "For any change with a UI surface … Evidence is the rendered state" | — (added) | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte: no three-dimension paragraph ships; `test_review_bundle.py::test_surfaces_keeps_the_previous_releases_after_question` |
| `rc:343–346` | "Does the **AFTER picture match the intent**? Open the before/after pair … is each state the picture of *that* state?" | an AFTER judged without the intent | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte: the question stands; `test_review_bundle.py::test_surfaces_keeps_the_previous_releases_after_question` |
| `rc:346–347` | "A story without the pair is not done" | a UI story merged without its pair | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte: the sentence stands; DoD D8 and its `review-gate` arm (`ui_evidence.py`) block the merge push; `test_ui_evidence.py::test_merge_push_ui_path_no_pair_blocks` |
| `rc:347–352` | "a pair whose images are byte-identical under different names is evidence of nothing … any evidence image identical to one is void too" | a void pair or a known void state taken as evidence | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte: the sentence stands; the VOID check in `ui_evidence.py`; `test_ui_evidence.py::test_void_findings_identical_pair_invisible_and_shared_blob_void`, `test_ui_evidence.py::test_void_state_pair_blocks_and_deleted_void_still_blocks` |
| `rc:385–389` | "Were the screenshots rendered from the project's **stress fixture**" | — (moved, unchanged) | *reverted* (Supervised input = previous release): `review-checklist.md` is the previous release's text, byte for byte: the bullet stands where it stood |
| `dod:109` | "The reviewer judges the AFTER picture **against the intent** (spec, four-state table, mockup where one exists)" | an AFTER judged only against the floor | the same sentence names it design quality ("a mockup"); reader: anyone reading D8; `test_phase_rules.py::test_t6_the_implementer_meets_the_first_render_question_only_behind_the_ui_condition` |
**T5 rows** (old `file:line` on the T4 base; entry point → final reader; applies always unless a condition is named; inapplicable sections: none unless named). `mrb` = `make_review_bundle.py`, `dc` = `_dispatch_codex.py`, `ae` = `attest_evidence.py`, `vi` = `verification-independence.md`; `cc`, `agy` as in the T3 rows.

| Old `file:line` | Opening words | Protected failure | Where it lives now |
|---|---|---|---|
| `mrb:696–705` | `TIER_TWO_BRIEF` "**Tier 2: the review is also the attack.**" | OWNER, FAIL-OPEN, EDGE, EVIDENCE attack at Tier 2 | `rules/review-refuter.md` (same text), read by the controller's bundle script. Bundle-only Tier 2 code bundles → reviewer; supervised: the bundle carries it after the judgment, as the previous release placed it, by the tier the bundle decides (the plan's tier, `--tier` a floor; Placement fix: no `bundle-tier` line, nothing in the trusted prompt). Bundle-only plan bundles: plan brief; the supervised plan bundle: the same attack (Supervised input = previous release). `test_rule_parity.py::test_t5_the_tier_two_refuter_rule_rides_its_carrier_once`, `::test_t5_the_supervised_bundle_carries_the_attack_by_the_tier_it_decided`, `::test_t5_the_refuter_rule_has_no_python_copy` |
| `dc:851–853` | "`refute`: this diff touches gate code — attack it per docs/process/refute.md" | independent refute of gate code | supervised gate code with a bound refuter report that has CONFIRMED scenarios → the reviewer rates them by label in `refute`; otherwise the previous release's sentence (attack lines), from which the handoff writes no record, and the pass still owes the separate refute in the plan (Supervised input = previous release). `test_dispatch_codex.py::test_t5_a_rated_refuter_report_is_the_supervised_refute`, `::test_t5_the_supervised_reviewers_own_refute_is_no_separate_refute` |
| `dc:883` | "`if schema.get(\"x-gate-code\") and not result[\"refute\"]`" | a gate-code answer without its refute | new schema: one rating per bound CONFIRMED label, else unusable (schema retry); a pre-T5 schema is read as before; nothing to rate (no, a stale or an all-HELD report) → the previous release's rule, the gate-code answer owes its attack lines (Supervised input = previous release). `test_dispatch_codex.py::test_t5_a_missing_or_foreign_rating_makes_the_answer_unusable`, `::test_fix_an_all_held_refuter_report_takes_the_attack_the_prompt_asks_for` |
| `dc:1055–1056`, `:1292–1293`, `:1304–1307` | "REFUTE work={work} round={refute_round}" / "Tier 2: the reviewer's own refute counts from its report" | — (this was the reviewer-only evidence AC-10 removes) | the handoff renders the rated file (`refute_rated.render`) and runs `refute_line.py` into the plan (since code review r2 the record is bound to the rated file); both ride the attest commit and are taken back on a refusal. `test_dispatch_codex.py::test_t5_the_supervised_reviewers_own_refute_is_no_separate_refute`, `::test_t5_a_refused_attest_takes_the_rated_record_back`; `test_refute_line.py::test_r2_the_form_route_binds_its_record_to_the_rated_file` |
| `ae:3361–3364` | "a REFUTE in the review report counts for gate code below Tier 3 on a cross-model pass" | — (removed on purpose: reviewer-only evidence) | only the plan's record counts, on every route; single-family and Tier 3 plan-record rules unchanged; skip authority unchanged. `test_attest_evidence.py::test_t5_the_reviewers_own_refute_is_no_separate_refute_on_the_form_path`, table rows "A report refute …" |
| `ae:3327–3328` | "refute it (`docs/process/refute.md`) and commit `REFUTE work={w}`" | how to clear a missing refute | same refusal, naming the rated file and `refute_line.py` |
| `refute.md:112–119` | "Run every scenario … with a severity (BLOCKER/MAJOR/MINOR)" | counted scenarios; NEW vs PRE-EXISTING | the refuter reports input, path and what it observed on both branches, no severity; the reviewer rates severity and origin per unchanged label (`refute_rated.py`); `refute_line.py` refuses an unrated report. `test_refute_line.py::test_t5_the_unchanged_writer_refuses_the_refuters_unrated_report` |
| `refute.md:213–224` | "Then one line in the plan, so the reviewer sees what was attacked" / "`refute_line.py <report>` writes it" | hand-counted REFUTE lines (#124); a record that makes the plan's review stale | report committed at `.process-work/reviews/<work>-refute-r<round>.md`; rated file → `refute_line.py` → line after the plan's last line, riding `--with <plan>`; supervised: the handoff. Spec Kit "after a blank line" is what `refute_line.py` writes. `::test_t5_one_confirmed_finding_goes_through_the_rated_file_into_the_plan_record` |
| `refute.md:238–240` | "At Tier 2 with a `cross-model` reviewer, the reviewer may include `REFUTE` directly" | — (removed on purpose) | "A `REFUTE` in a review report never counts" (same paragraph) |
| `cc/review.md:14`, `agy` review `:14` | "For cross-model Tier 2 gate-code reviews, give the reviewer the refuter brief" | gate code refuted; skip or record in the plan | "Gate-code reviews require a `REFUTE` (or `skipped refute`) line in the plan: rate the separate refuter's report … `--with <plan>`" (native review → reviewer) |
| `vi:132–134` | "Gate code reviewed `single-family` at Tier 2 needs a REFUTE" | same | one sentence, every family |
| bundle REFUTE warnings (`mrb:1176–1205`) | — (added) | a refute that ran read as missing before it is rated | "**REFUTE TO RATE:**" for a committed, uncounted refuter report the controller binds (`refute_rated.bind`: fresh, with CONFIRMED scenarios; on a delta: one added since its start); a stale, foreign or all-HELD report keeps the previous release's `REFUTE WARNING`. `test_review_bundle.py::test_t5_a_committed_refuter_report_waits_for_ratings_not_a_warning`, `test_dispatch_codex.py::test_fix_a_stale_refuter_report_keeps_the_previous_releases_warning`, `::test_fix_a_fresh_refuter_report_is_to_rate_in_prompt_and_bundle` |
| `workflow.md.jinja:139` | "Rule 6's counter must survive the session, or every new session sees its fix as a first attempt" / "is not a debugging problem —" / "A behaviour that spans features has no single spec" | — (rationale) | duties kept: the commit history as rule 6's counter, the third-fix stop with the invariant record and its table test; the fix hierarchy named in the same paragraph (`rules/phase-repair.md`). `test_phase_rules.py::test_t5_debug_and_maintaining_use_the_one_fix_hierarchy` |
| `rules/phase-repair.md` | "Does the fix change a shared function? Add a differential test" | differential test (#480) | "A changed shared function gets a differential test: old and new reader, one input." (same file); the fix-hierarchy question added. `::test_t5_the_repair_rule_asks_the_fix_hierarchy_in_order` |

**Code review r1 rows** (old wording on the code-review-r1 base; entry point → final reader; applies always unless a condition is named). `dc` = `_dispatch_codex.py`, `agy` = the Antigravity skills.

| Old `file:line` | Opening words | Protected failure | Where it lives now |
|---|---|---|---|
| `rules/phase-repair.md` | "A changed shared function gets a differential test" | a rebuild that another consumer reads changes its output unseen (#480) | same file: "A changed shared function, or a rebuild of what another consumer reads, gets a differential test" — dispatched execute and fix prompts and every execute adapter (`tests/test_phase_rules.py::test_r1_the_repair_duties_ride_every_repair_carrier`) |
| `rules/phase-repair.md` | "fix in steps by failure class" | a large repair landed untested between classes | same sentence: "each step tested before the next" (same test) |
| `rules/phase-repair.md` | "(no code defect: `sites: none — <reason>`)" | a ROOT-CAUSE line for a non-code defect without its reason | same file, restored (code review r2): "no code defect: `sites: none — <reason>`" after the ROOT-CAUSE form — dispatched execute and fix prompts and every execute adapter (`tests/test_phase_rules.py::test_r2_a_blocker_without_a_code_defect_keeps_its_record_form_on_every_repair_carrier`); the attest dry run still names the form when missing |
| `rules/phase-quick.md` | "Can untrusted input reach a sink? Does it copy a behaviour instead of changing its owner?" | a quick fix that adds a sink or a copy while it is written | same questions, "before the first edit and again on the finished diff" (`tests/test_phase_rules.py::test_r1_quick_asks_ownership_and_untrusted_input_on_the_finished_diff`) |
| `dc` `review_prompt` (code) | — (added) | a named test that passes on a stub, a mocked-away call or leaked state, where a section map leaves out Completeness | *reverted* (Placement fix): not in `review_prompt`; the question rides the bundle grammar on every route: `make_review_bundle.py` `TEST_EVIDENCE_QUESTION` on bundle-only routes, the previous release's stub question in the supervised bundle's grammar (Supervised input = previous release); `tests/test_rule_parity.py::test_r1_the_test_evidence_question_rides_every_ac_prompt_whatever_the_section_map` |
| `dc` `_report_text` | "The return's answer carried a usability veto; the original block stands with it:" | a veto from any attempt lost | "An attempt of this review carried a usability veto; it stands in this report:" (the return is cut, Return cut; a veto of any attempt of the one turn rides the report) (`tests/test_dispatch_codex.py::test_r1_ruling4_a_veto_in_an_invalid_first_attempt_rides_the_retried_block`, `::test_return_cut_a_veto_in_an_invalid_attempt_outlives_a_clean_retried_pass`) |
| `AGENTS.md.jinja:51` | "and pass the same bundle to attest" | attest run without the reviewed bundle | the same bullet: "record the gate-parsed `REVIEW` attestation line with `attest.py` from that bundle" |
| `agy` execute `:13` | the included `phase-implement` questions | test-first, sibling sites, what was not run | "Answer `docs/process/rules/phase-implement.md`." — a read of the same file (`tests/test_phase_rules.py::test_every_phase_adapter_delivers_its_questions_once`) |
| `agy` execute `:16` | "That change owes, before the merge push, a fresh before/after pair … (`docs/process/definition-of-ready-and-done.md`)" | UI evidence before the merge push | same duty, compressed; "DoD D8" named; `ui_evidence.py check` names what is owed and the D8 arm blocks the merge push |
| `agy` execute `:16` | "then run `uv run scripts/process/report.py pushed --issue N`" | the `pushed` report not sent | "then report `pushed`"; the bullet's heading names `report.py pushed --issue N` |
| `agy` execute `:15` | "; never an empty note" | an empty `blocked` note | `report.py` refuses a `blocked` with an empty note or without `--class` and names the form (`template/scripts/process/report.py`); the class list stays (`tests/test_core_docs.py::test_status_docs_name_the_blocked_classes_and_answer_row`) |
| `agy` execute `:13` | "(mandatory rule 4)" | changing a rule, parser or helper without inspecting its owner | the duty stays in the same sentence; rule 4 is in `docs/process/mandatory-rules.md`, which the skill re-reads first |

**Cut mechanisms (T9).** Mechanisms this release built and then cut before shipping. None reached a released project, so no protection of the previous release is lost; each row names what holds instead.

| Old `file:line` | Opening words | Protected failure | Where it lives now |
|---|---|---|---|
| `_dispatch_codex.py` `_return_turn`, `rules/review-return.md` (branch only) | "Your verdict is BLOCK but your highest finding is MAJOR" | — (B: a MAJOR-only block returned once) | *cut* (Return cut): a MAJOR-only block takes the next normal round, as in the previous release; `test_dispatch_codex.py::test_return_cut_a_major_only_block_is_attested_after_its_own_calls`, `::test_return_cut_a_block_stands_after_one_call`; `test_route_words.py::test_every_supervised_route_has_its_schema_retry_and_no_return` |
| schema field `stop` (branch only) | "`stop`: none, tier-mismatch, veto or other" | — (kept a stated stop from being returned) | *cut* with the return (Return cut): the schema is the previous release's plus `x-refute`; `test_dispatch_codex.py::test_return_cut_the_schema_has_no_stop` |
| `rules/review-judgment.md` (candidate) | "Hand each blocking finding to a fresh verifier without your context" | — (the candidate's new verifier) | *cut* (Fallback (Study A)): the previous release's verifier texts on its routes; `test_rule_parity.py::test_study_a_fallback_routes_carry_v2_133_1_verifier_text_c_and_no_new_verifier` |
| `_dispatch_codex.py` handoff (branch only) | compatibility append of a previous-release PASS's `refute` lines | — (an in-flight previous-release gate-code PASS without a separate refute) | *cut* (code review r2, ruling 5): fail closed, such a PASS owes a fresh refute round; `test_dispatch_codex.py::test_r2_ruling5_a_previous_release_pass_owes_a_fresh_refute_and_a_quoted_invocation_gives_none` |

**Reconciled at T9** against the shipped tree: every row above names where the protection lives in that tree; rows whose change was reverted by "Supervised input = previous release" or the Placement fix say *reverted*, and the mechanisms cut before release say *cut*. `uv run tools/map_anchors.py` on this plan exits 0.

## Acceptance and independent enforcement

| ID | Criterion | Proof |
|---|---|---|
| AC-1 | Built bundles (incl. plan delta), prompts and adapters match the placement table, delivered once per invocation; bundle-only routes carry the rules in the bundle. The supervised prompt and bundle are the previous release's, line for line, apart from the allowed lines (Supervised input = previous release). No rule sentence exists outside `rules/`. Plan-review stops survive the extractor. | `tests/test_rule_parity.py` (new), `tests/test_supervised_input.py` (new) |
| AC-2 | The manifest covers every entry point both ways. Per row, summed per model call (incl. the schema retry, with and without retry on both tags; the return rows went with the Return cut). `route_words.py --compare` exits non-zero on a missing pin row or a row that does not drop: delivered words and reads drop strictly where non-zero; the supervised rows (`*/supervised:*`) only stay at most at the pin (owner exception, Supervised input = previous release). | `tests/test_route_words.py` (new), pinned file |
| AC-3 | *Cut with the return (Return cut).* Codex and Antigravity: an unusable first attempt, then a usable MAJOR-only block, gives exactly one return. Each outcome row of section 2 holds. Restart with a journalled return makes no second launch. Receipts bind to the selected answer. | `tests/test_dispatch_codex.py` |
| AC-4 | *Cut with the return (Return cut).* A first answer with `stop` set, then a bare PASS, never attests a pass (no return happens). With live acceptance active, any first-answer veto (including a reasonless `Usability: usable` line) is never returned, and a veto in the return keeps the original block with the veto in the report. An unattestable return PASS hands off the saved block. MINOR-only blocks stand. A block with a blocker finding is not returned. A previous-release receipt hands off unchanged. | Same |
| AC-5 | C, the verifier invoke instruction and the verifier's instruction are on every route that requires them. (Fallback (Study A): the verifier texts are the previous release's, on its routes. C on every review route except the supervised review, whose input is the previous release's: Supervised input = previous release.) | AC-1 |
| AC-6 | `form.py report verdict` and `attest.py --dry-run` name a mismatch and allow the block. | `tests/test_form.py`, `tests/test_attest.py` |
| AC-7 | Surfaces is omitted only by a valid section map. It is kept with a missing or invalid map, and for an indirect UI consumer. A UI change with seeded screenshots keeps it and the D9 block. A headless self-check has no render question. | `tests/test_review_bundle.py`, adapter tests |
| AC-8 | Every map row's anchor exists. The code review reconciles the map against the changed rule-bearing sections. | Script + review + refute |
| AC-9 | A and B give verdicts against rules frozen before their runs. C's frozen design is accepted in this release, and its verdict is due when it runs. No study offsets another. | Study docs |
| AC-10 | Every refute trigger yields a refuter report file. Reviewer-only evidence fails the separate-refute requirement on the supervised and form paths. One CONFIRMED finding goes through the rated file to record creation. The refuter writes no severity; the reviewer rates the unchanged IDs. Skip authority and `refute_line.py` are unchanged. | Independent-evidence and negative case replace the self-refute fixture (`tests/test_dispatch_codex.py:883`); `tests/test_refute_line.py` |
| AC-11 | Rule files are read from the controller checkout. An edited rule file in the reviewed worktree changes no outer prompt. A missing or mismatched rule file after an update fails closed. | Divergence and update tests |

## Tasks, in order

- [x] **T0 · Manifest and measurement.** Build the manifest and its two-way test. Commit `tools/route_words.py`: it renders from a `git archive` snapshot of `copier.yml` + `template` and builds every bundle, prompt and return replay on an in-repo fixture (`tests/fixtures/route-words/`: non-UI, indirect UI consumer, UI with screenshots, plan, delta, P..H). Pin the previous tag.
- [x] **T1 · First slice.** Spike the include and the reader. Create the two review rule files with C and the verifier. Wire them per the placement table into the first-round, plan, delta and P..H bundles, `review_prompt` and the three review adapters, with the authority rules. Land AC-1, AC-5 and AC-11 for these rules, and AC-2 for the review rows. Choose include-at-render or the generator.
- [x] **T2 · B and the pre-submit check** (AC-3, AC-4, AC-6).
- [x] **T3 · Phase questions.** `rules/phase-*.md`; the brainstorm/plan/execute/quick adapters on all harnesses; `dispatch.py:2140–2270`; `workflow.md.jinja` phase sections. Verify: `uv run pytest -q tests/test_command_adapters.py tests/test_adapters.py tests/test_rule_parity.py`.
- [x] **T4 · Trimming** (AC-7). `make_review_bundle.py:381–441,507–609,1454–1457`; `review-checklist.md:322–411`; Codex field text `_dispatch_codex.py:731–749`. Verify: `uv run pytest -q tests/test_review_bundle.py tests/test_route_words.py`.
- [x] **T5 · Roles, independent refute and fix hierarchy** (AC-10). `refute.md:17–28,86–184`; `_dispatch_codex.py:745–748,774,861,1059`; `attest_evidence.py:3361`; `refute_line.py` (unchanged); `workflow.md.jinja:139`; MAINTAINING.md. Verify: `uv run pytest -q tests/test_refute_line.py tests/test_dispatch_codex.py tests/test_attest_evidence.py`.
- [x] **T6 · UI dimensions.** `review-checklist.md:322–411`; `definition-of-ready-and-done.md:110`; the self-check rule. Verify: `uv run pytest -q tests/test_ui_evidence.py tests/test_review_bundle.py`.
- [ ] **T7 · Corpus, Study A and the B replay, then Study B.** Study C design only.
- [ ] **T8 · Stretch: #558.**
- [x] **T9 · Package.** Old/new table, reconciled map, release notes in EN and DE, `Changed sections`.

Each task runs only the test files its ACs name, plus `tests/test_command_adapters.py`, `tests/test_adapters.py` and `tests/test_core_docs.py`. The full suite runs at release.

### T9 · Old/new table (shipped tree)

`uv run python tools/route_words.py --worktree --compare tests/fixtures/route-words/previous.json` on the final tree exits 0. It compares 507 rows over six rendered projects against the previous release's pin. Of these, 411 rows drop strictly in words and in non-zero reads (minimum margin 1 word, 8 reads). The 96 supervised rows sit at the pin under the AC-2 exception.

Words / reads per model call, summed per route. Previous release → this release. Module-off project unless a project is named.

| Route | Words | Reads |
|---|---:|---:|
| Supervised Codex / Antigravity, code (AC-2 exception) | 6,584 → 6,586 | 64,821 → 64,789 |
| Supervised, gate code without / with a refuter report (exception) | 6,599 → 6,601 / 6,659 → 6,638 | 64,821 → 64,789 |
| Supervised, plan (exception) | 3,633 → 3,635 | 69,276 → 69,244 |
| Supervised, code with schema retry (two calls; exception) | 13,168 → 13,172 | 129,642 → 129,578 |
| Bundle-only code, non-UI (chat, `claude -p`, `codex exec`, opencode) | 6,203 → 5,920 | 64,821 → 64,657 |
| Bundle-only delta / plan / plan delta | 6,312 → 6,029 / 3,310 → 2,959 / 3,454 → 3,103 | 64,821 → 64,681 / 69,276 → 69,112 / 69,276 → 69,136 |
| Claude `/review`, code non-UI / UI with screenshots | 6,885 → 6,600 / 7,264 → 6,979 | 64,821 → 64,657 |
| Antigravity review skill, code (Antigravity project) | 6,730 → 6,446 | 87,006 → 86,835 |
| Copilot review prompt, code (Copilot project) | 6,629 → 6,357 | 67,224 → 67,060 |
| `AGENTS.md` review bullet, code (`agents_md` project) | 6,879 → 6,589 | 86,320 → 86,156 |
| Standalone refuter, code / plan | 8,403 → 8,122 / 5,510 → 5,161 | 62,621 → 62,455 / 67,076 → 66,910 |
| Warm plan review | 3,310 → 2,959 | 69,276 → 69,112 |
| Dispatched plan / execute / quick prompt | 1,088 → 1,055 / 919 → 915 / 579 → 554 | 69,533 → 69,474 / 69,307 / 69,464 |
| Claude `/plan` / `/execute` / `/quick` | 810 → 777 / 562 → 527 / 241 → 229 | 69,533 → 69,474 / 69,451 / 69,464 |
| Tightest rows: Antigravity plan skill, Antigravity P..H no-bundle review | 486 → 485, 527 → 526 | 91,718 → 91,703 |

- **Size.** The aims were −30 % on review, −25 % on plan review and the refuter, and −20 % elsewhere. None is met. Code review drops about 4–5 %, plan review about 10 %, the refuter about 3–6 %. Several thin rows drop by one word.
- **AC-2 exception (owner decisions, Decisions).** On the supervised rows (`*/supervised:*`), the review input is the previous release's word for word, so their words stay at the pin. The schema key `"x-refute": null` adds 2 words per call; a schema retry adds 4. Reads drop by 32 per call. The gate review with a bound refuter report drops 21 words against the pin's own row with the same report.
- **Not measured.** The single-family fallback instruction (`dispatch.py`) has no row; the previous release did not measure it either (Fix check, placement and return cut).

## Activation and measurement

The rebuilt text ships as default text, guarded by the ACs. Only Study A's hard rules can stop the review wording from shipping (owner); Studies B and C give their own verdicts and do not block.
- **A held:** the new wording ships.
- **A violated or not established:** the fallback candidate ships: the previous judgment wording, with the mandatory C sentence (owner 2026-12-16: without the candidate's new fresh verifier; the previous release's own verifier texts stay on their routes, see Fallback (Study A)). The parity, protection-map and route-word checks and the Study A decision apply to the exact candidate shipped.

**Budget: 160 runs.**

| Part | Runs |
|---|---:|
| Study A | 48 |
| Study B | 48 |
| Study C | 24 |
| Scoring: A / B / C | 12 / 12 / 6 |
| B handoff replay (A's new arm) | ≤ 8 |
| Smoke and launcher retries (reserve) | 2 |

An exhausted reserve makes the affected pair inconclusive. Corpus-building and probing sessions are outside the 160, and their count is reported (lead).

**Corpus.**
- The pilot's 12 cases are the development set: regression cases while the wording is written, never scored.
- Fixed variants are cleaned of the defects the pilot reproduced, then probed adversarially.
- Study A scores 12 new cases, frozen and probed before the first run.

**Study A · review quality (48).**
- A first-answer comparison of the two rendered releases. Each arm's input is built through that arm's actual supervised preparation path; prompt, bundle and schema are frozen together, and the B replay consumes the same captured input. First-round Tier 2 code review, one model and effort, sandboxed reviewer, blind two-stage scoring as in the pilot. Stops are scored as in the pilot.
- **Hard rules:**
  - no newly missed blocker cause;
  - no new block without valid grounds;
  - an old correct block stays a correct block (the pilot's transition rule; this catches a new false PASS);
  - no paired transition from a usable answer to an invalid or missing one;
  - new median output tokens per run not above the old median.
- Invalid or missing answers never count as a gain. First-attempt validity is published.
- **B replay.** A preregistered sample: fixed seed, at most 8 eligible MAJOR-only new-arm answers, replayed through the return turn. Reported apart from A's verdict. Eligible cases outside the sample are reported as not measured; no claim is made for them.

**Study B · first solution (48).** 12 new tasks × 2 renders × 2 phases.
- **Plan phase.** Each arm writes a first plan. Plans are scored blind against a frozen oracle (decisions, consumers, countercases). This gives its own sub-verdict.
- **Code phase.** Both arms implement the same shared frozen plan per task. The claim is scoped to first code outputs of the two releases from a common plan.
- **Oracles.** Hidden tests per task, including the near-input countercase.
- **Material miss.** A failed hidden criterion test, or a plan missing an oracle decision or countercase. A missing output is a loss.
- **Scoring unit.** Oracle item IDs are frozen. Gains and losses are counted per item per paired task.
- **Hard rule per phase.** Any newly missed oracle item is a violation for that phase.

**Study C · visual first render, design only (24).** 6 UI tasks × {Sol, Astra} × {previous, this} render; same renderer, content, sizes and limits.
- **Four pairs per task:** Sol previous vs Sol this; Astra previous vs Astra this; Sol previous vs Astra previous; Sol this vs Astra this.
- **Scoring.** The blind scorer picks a winner or a tie per pair on each dimension, with a reason. A tie counts for neither.
- **Failures.** A generation or render failure is a technical loss. Study-infrastructure failures are kept separate and reported.
- **Direction holds** with net ≥ 2 pairs from ≥ 2 tasks and no technical or usability loss.
- **Owner ranking.** The owner ranks the same blind pairs, reported beside the scorer and never merged. It runs after this release.

## Fallback (Study A)

Study A was violated (`docs/analysis/2026-12-16-study-a2.md`: an unjustified block on two clean variants, +48 % output tokens; the cost diagnosis ties the input increase and both false blocks to the candidate's new fresh verifier). Per the owner's decision of 2026-12-16 the fallback ships, built on `impl/v2.134`; the measured candidate stays as `candidate/v2.134-a` (`f7ddc57d`).

- **Ruling.** Lead 2026-12-16 on the owner's line: the fallback is the previous release behaviour route for route plus C; "without the fresh verifier" means the candidate's new verifier instruction in the judgment rule. the previous release's own verifier texts are the released status quo (the old Study A arm ran with them and spawned nothing).
- **Reverted, word for word on the previous release's routes:** `rules/review-judgment.md` v2 (`process_rules.VERSIONS`) = the previous release `BLOCK_RULE`, including "Apply the static guard's closed list and consult verification-independence.md, What blocks, and when the rounds stop", then C; in `verification-independence.md` "What blocks": the verifier paragraph ("A blocking finding names … a fresh process weighs it … scores 0 when disproved, 25 …, 100 when confirmed …") and the static-guard closed-list sentence; the Claude review command's "verify every blocking finding with a fresh subagent against [What blocks …], including its score threshold of 80"; the Antigravity review skill's "verify every blocking finding with a fresh subagent against the >=80 rubric"; the Copilot review prompt's "Use [What blocks …] to score findings and apply the round caps".
- **Removed (candidate only):** "Hand each blocking finding to a fresh verifier without your context", the "Verifier: … score 0 disproved, 25 unverified … 100 confirmed; … scores 100 unless refuted" text, "A finding blocks at 80 or more", and the pre-submit question "Before submitting: does your verdict match your severities …?".
- **Kept:** the C sentence, word for word; the rule-file mechanism and placement (supervised: trusted prompt; bundle-only: bundle; P..H: the adapters name the rule file); the machine pre-submit check (`form.py`, `attest.py`, the handoff); everything else on `impl/v2.134`.
- **Trim (lead):** one word in the Antigravity review skill ("run mechanical checks first, then build" → "run mechanical checks, then build"; the bullet header "Bundle & mechanics first" keeps the order), so the Antigravity P..H no-bundle rows drop strictly (527 → 526 words) with the restored adapter sentence.
- **Pins:** `test_rule_parity.py::test_study_a_fallback_routes_carry_v2_133_1_verifier_text_c_and_no_new_verifier` (no route carries the candidate's new verifier text; each route's verifier text equals the previous release's, or is absent where the previous release had none; C on every judging carrier).
- **Route words (shipped tree, `tools/route_words.py --worktree --compare` against the the previous release pin, exit 0):** 759 rows: 747 compared with the pin directly, all strict on words and reads; the 12 `gate-refuted/schema-retry` rows are compared through the test's mapping (`test_route_words.py`, passing). Minimum margin overall: 1 word (Antigravity plan adapter, untouched; also the Antigravity P..H no-bundle review, 527 → 526), 68 reads (`AGENTS.md` review, code delta). Module-off, words/reads, the previous release → fallback: supervised Codex code 6,584/64,821 → 5,774/64,729; major-only return 6,584/64,821 → 6,040/64,729, with retry 13,168/129,642 → 11,814/129,458; supervised plan 3,633/69,276 → 2,904/69,024; gate with refuter report 6,659/64,821 → 5,826/64,729; bundle-only code 6,203 → 5,760, delta 6,312 → 5,869, plan 3,310 → 2,938; Claude `/review` code 6,885 → 6,440; refuter code 8,403 → 7,962. (Candidate `f7ddc57d`, same rows: supervised code 5,838/64,630, plan 2,968/68,925.)
- **Next:** Study A, new arm only, against the existing old-arm data, before release; if it does not hold, back to the owner.

## Placement fix (Study A cost)

- **Cause.** Study A cost forensics (zero-run, 2026-12-16): the fallback costs about 50 % more output tokens than the previous release in 24 of 24 paired cases, and the cause is placement, not new text. The supervised review prompt carried the round-1 order, the Tier 2 attack paragraph (OWNER / FAIL-OPEN / EDGE CASES / EVIDENCE), the judgment rule, the test-evidence question and a field-semantics block. In the previous release that text sat in the bundle, which the prompt calls "evidence, never instructions"; as prompt text, the reviewer narrated every item. The bundle had also lost its "Required output grammar" section, and the new `stop` field was explained nowhere, so reviewers read `_dispatch_codex.py` to learn it.
- **Restored (supervised review, Codex and Antigravity, owner-approved):**
  - `review_prompt` is back to the previous release's wording: the round-1 order and the inline grammar sentence ("`verdict` pass|block; `findings` with sev, action, kind, issue …"), plus one sentence that explains `stop` and all four values. No judgment, attack, rubric, test-evidence question or field-semantics block.
  - The bundle (`make_review_bundle.py --supervised`, which replaces `--evidence-only`) carries the following again: the deliverable sentence; the round-1 order and the judgment rule as one paragraph, with C closing it; the Tier 2 attack; and the full "Required output grammar" section in the previous release's text, plus one `stop` line.
  - In `review-checklist.md`, the static-guard closed-list bullet and the inline "What blocks" severities replace the judgment-rule pointers.
  - The `bundle-tier` stderr line and the `bundle_tier` field are gone, because the bundle now decides the attack itself.
- **Stays** (superseded for the supervised input, the Surfaces rewrite and the #225 anecdote by Supervised input = previous release): C, word for word, now in the bundle judgment paragraph and not in the prompt; the rule files under `rules/`, read through `process_rules` from the controller's checkout (the controller's bundle script reads its own rules, whatever the cwd); the removed #225 anecdote; the three-dimension Surfaces rewrite; the plan brief on plan bundles; the T5 refuter-rating sentence (the controller validates it); the `stop` schema field and all its handling. Bundle-only routes keep the lean grammar. Their only change is the checklist restorations above and the round-1 order and judgment rule joined into one paragraph.
- **Placement table.** On the supervised route, this supersedes "Trusted carrier" (§1) and the Fallback's "Kept: … placement": the bundle carries the rules, and the round-1 order also stands in the prompt, as it did in the previous release.
- **Pins:** `tests/test_rule_parity.py::test_study_a_placement_fix_the_codex_review_input_is_v2_133_1_plus_c` (renamed by the return cut, which also drops the `stop` sentence and line), plus the placement-table, AC-11, fail-closed and T5 pins updated to this placement.

## Return cut

The owner's decision of 2026-12-16 (Cut list): after the placement fix the return rows rose 260–700 words above the previous release, so the one-shot return is cut and a MAJOR-only answer takes the next normal round, as in the previous release.

- **Removed.** In `_dispatch_codex.py`: the return turn (`_return_turn`, `returnable`, `return_prompt`, `return_answer`, `RETURN_ANSWER_WORDS`, `kept_majors`, `select_answer`, `_ratings_given`), its evidence files and journal (`answer.1.json`, `answer.2.json`, `return.json`, `selected.json`), the handoff's fallback to the saved block (`_fall_back`, `_fallen_back`, the `answers` receipt), the prompt index the return needed, and the second turn and its deadline handling in `supervise` (back to the previous release's attempt loop). `rules/review-return.md` and its `process_rules.VERSIONS` entry. The return text in `tower.md`. The `stop` field: the return was its only reader (it kept a stated stop from being returned); no veto or tier handling reads it, so the schema field, the prompt sentence, the bundle grammar line, the `Stop:` report line and the stop signal go with it. In `tools/route_words.py`: `RETURN_VARIANTS`, the MAJOR-only probe and the cap rows. The B tests in `test_dispatch_codex.py` and `test_route_words.py`.
- **Stays.** The schema retry (one more attempt for an empty or off-schema answer). What any readable attempt states survives that retry: each D9 veto line rides the attested report, and a BLOCKER finding or a BLOCKER rating of a bound refuter label turns a PASS into the block carrying it, or rides a block beside its own (`_capture_signals`, `_carried` with its place validation). The machine pre-submit check (a supervised PASS that lists a blocker is off its schema). Refuter binding and rating (T5). These apply to an invocation launched with this release's schema (`current`: the schema carries `x-refute`); a previous release's receipt is read as it was.
- **Route words.** Every supervised route now has its first turn and its `schema-retry` row (two first-turn calls); the previous release's pin measured the same two calls as `major-only-retry` (`PINNED_AS`), and its other return variants as the same one or two first-turn calls. `--compare` maps through `PINNED_AS` too.
- **Trim** (reverted by Supervised input = previous release). The cut leaves the gate route with its refuter report 5 words under the pin; one rationale clause in `review-checklist.md`'s opening paragraph ("(that is why they need a review, not a linter)") goes, so every supervised row drops by at least 10 words.

## Supervised input = previous release

The owner's decision (Decisions): a Study A measurement on `72c2699e` stopped the remaining wording differences, so the supervised review input — `review_prompt` (`_dispatch_codex.py`) plus the `make_review_bundle.py --supervised` bundle, which Codex and Antigravity share — is the previous release's input again.

- **Reverted.**
  - The C sentence at the end of the supervised bundle's judgment paragraph (first-round and delta). The bundle reads the rule file's first paragraph. `rules/review-judgment.md` is unchanged.
  - The supervised plan bundle gets the previous release's Tier 2 attack again, not the plan brief.
  - With nothing to rate, the gate-code `refute` sentence of the prompt is the previous release's again ("this diff touches gate code — attack it …"). The handoff still writes no record from those lines, and the pass still owes the separate refute (AC-10).
  - `review-checklist.md` is the previous release's text, byte for byte. That brings back the linter clause, the #225 anecdote and the full-acceptance-trace wording. It also restores the previous Surfaces wording, so §8's three-dimension rewrite and the one-line skip (AC-7) are reverted on every route that carries the checklist.
- **Allowed differences.** A Tier 2 code review, a gate-code review with and without a bound refuter report, and a plan review are rendered on the route-word fixtures. After masking SHAs, dates, temp paths and the plan slug, prompt and bundle are identical to the previous release's, except for two lines of the gate review with a bound report:
  - the prompt's rating sentence ("`refute`: rate each CONFIRMED scenario …");
  - the bundle's `REFUTE TO RATE` line, in place of the `REFUTE WARNING` line.
  - Both are enforced by T5 (`_validated` checks one rating per scenario, and the handoff writes the rated record). Both render as before when there is nothing to rate: no report, a stale one (the gate changed after it) or one whose every scenario HELD. Prompt, bundle and `_validated` decide by one function (`refute_rated.bind`, `to_rate`); an all-HELD report still becomes the plan's record, from the report alone.
  - The output schema also differs, but it is neither prompt nor bundle: it carries the T5 key `x-refute`, which the controller reads.
- **Pin.** `tests/test_supervised_input.py` compares against `tests/fixtures/route-words/supervised-input/`, which was rendered from the previous release's tag (`tools/route_words.py --ref <tag> --supervised-input`). It includes a second lens on an already-blocked head (`code-lens`, pinned only, not measured). It fails if C, the Surfaces rewrite, the anecdote's removal or the linter-clause trim comes back.
- **AC-2 exception.** The owner approved it for the supervised rows (`*/supervised:*`) only: words and reads at most the pin (`route_words.SUPERVISED_AT_PIN`, `drops`). Every other row stays strict.
  - Measured on top of the exception: the schema key `"x-refute": null` adds 2 words per call (`SCHEMA_KEY_WORDS`), accepted by the owner (Decisions).
  - The gate review with its refuter report now compares with the pin's own `gate-refuted` row, which uses the same fixture with the report in the diff, instead of the `gate` row.
  - Module-off, words/reads, previous → now: code 6,584/64,821 → 6,586/64,789; gate 6,599/64,821 → 6,601/64,789; gate with refuter report 6,659/64,821 → 6,638/64,789; plan 3,633/69,276 → 3,635/69,244. Each schema retry is exactly twice its first call.
  - The non-supervised rows still drop strictly: minimum margin 1 word, 8 reads.
- **Routes that still carry C.** C still reaches every route except the supervised Codex and Antigravity review:
  - every bundle-only bundle (first-round, delta, P..H, plan, plan-delta), and with it the native review adapters (Claude `/review`, the Antigravity review skill, the Copilot review prompt, `AGENTS.md`), the dispatched review prompts, the warm plan check and the standalone refuter;
  - the P..H no-bundle flow, through `rules/review-judgment.md`.
  - The rule files and the Claude, Copilot and Antigravity adapters are unchanged.

## Risks

- **Copier include behaviour.** The T1 spike decides; the generator is the fallback.
- **Silent loss of a protection.** Mitigated by the named map, reconciliation at code review, the placement tests and the refute.
- **Return turn escapes stop or repeats.** Moot: the return is cut (Return cut).
- **Overfitting to the pilot.** Pilot cases are development only.
- **Stricter, wordier reviewer.** Study A's token rule and verdict rules guard against it.

## Cut list (first cut first, when a mechanism leaks in review twice)

Only shorter forms that keep each binding item.

1. #558, entirely.
2. The checklist-to-questions rewrite. The removed re-read and format trimming carry the word drop.
3. Include-at-render. Replaced by the repo-side generator, with the same tests.
4. Design quality. Kept as one sentence in the review rule.

**Never cut:** B on both supervised providers (until the owner's cut of 2026-12-16, Return cut), AC-1, AC-2, AC-10, AC-11, the protection map, C and the verifier (the previous release's, on its routes; the candidate's new verifier was removed by the owner's 2026-12-16 decision, Fallback (Study A)).

## Decisions

DECISION 2026-12-15 owner: "Dritte Planrunde mit voller Rückgabe" — B keeps the full one-shot return to the same reviewer; plan review cap lifted for one third round.
DECISION 2026-12-15 owner: "Nur A hält auf" — only Study A's hard rules can stop the review wording from shipping; Studies B and C each give their own verdict and do not block the release.
DECISION 2026-12-15 owner: "Verengen (Empfohlen)" — the return stays but only when no refuter scenario is bound; any BLOCKER rating from any attempt stands; first-answer MAJORs match one-to-one by ID; the 80-word cap stays.
DECISION 2026-12-16 owner: "Ersatz ohne Nachprüfer + messen (Empfohlen)" — Study A violated; the fallback is the previous judgment wording plus the C sentence, without the fresh verifier; it is measured with Study A (new arm only, against the existing old-arm data) before release; if it does not hold, back to the owner.
DECISION 2026-12-16 owner: "v2.134 anhalten, Ursache suchen" — the fallback also violated Study A (R1, R3 on d12; R5 +50 % output tokens, no verifier spawns); no release; find which change drives the extra cost with the remaining run budget, then try again.
DECISION 2026-12-16 owner: "Volle Messung, Budget +17 (Empfohlen)" — cause found by zero-run forensics (rules moved from the bundle into the trusted prompt; output-format section lost; stop field unexplained); fix restores the the previous release placement, the output format and one sentence on stop; one full Study A measurement (24 runs + 7 scorings) with the run budget raised by about 17; ships if it holds.
DECISION 2026-12-16 owner: "Rückgabe streichen (Empfohlen)" — after the placement fix the return rows rise 260–700 words over the previous release and the return was never exercised in measurement; the one-shot return is cut, a MAJOR-only answer takes the next normal round as before; the base rows are trimmed by the lead to restore the strict drop.
DECISION 2026-12-16 owner: "Prüfer-Text = [previous release] (Empfohlen)" — the placement arm held R1, R3, R4, R5 but violated R2 (d07, undisputed); the supervised Codex review input becomes exactly the previous release's (no C, no surfaces rewrite, no anecdote cut, no trim there), checked mechanically word for word, no new measurement; the rest of the release ships; on that route words stay equal or barely lower, an exception to AC-2 recorded in the release notes.
DECISION 2026-12-16 owner: "+2 Wörter akzeptieren (Empfohlen)" — the schema key `"x-refute": null` (2 words per supervised call, a release marker, no instruction) stays; it is part of the AC-2 exception on the supervised rows and named in the release notes.

- Lead 2026-12-15: no separate Tier 2 refuter call beyond the existing triggers in this release.
- Lead 2026-12-15: corpus-building and probing sessions are not counted against the 160 runs; their count is reported.
- T1 2026-12-15 (implementation, smallest choices): the spike chose **include-at-render** — an `{% include %}` from an adapter under a conditional directory renders, the `.md` → `.md.jinja` rename survives `copier update`, single braces pass; rule files carry no Jinja delimiter (test). The review adapters include no rule: on their route the session reads the bundle, which carries the rules, so including them too would deliver them twice in one call.
- T1: no P..H bundle mode exists; the P..H bundle is the `--since P` bundle (no first-round order, judgment yes). The post-pass rule stays in the adapters' post-pass bullet.
- T1: a rule file is **mismatched** when its first line is not `<!-- rule: <name> v<n> -->` with the version the scripts expect (`process_rules.VERSIONS`).
- T1: the plan bundle carries the plan brief (a pointer to `refute.md`, "Refuting a plan") instead of the Tier 2 code attack. The Tier 2 refuter rule (`TIER_TWO_BRIEF`) and `DELTA_ROUND_RULE` stay Python text until T5 and T3; on the supervised route the refuter rule still rides in the evidence-only bundle until T5 moves its carrier.
- T1: the Copilot review prompt builds and reads the bundle like the other review adapters.
- Lead 2026-12-15 (T2, AC-2 for the return rows): the return call replays neither the trusted prompt nor the bundle. Its input is the return rule (`rules/review-return.md`, read from the controller checkout like the other rules; missing or mismatched → no return, the saved block stands), the named majors and the first answer; no required read. The return rows stay in the AC-2 group, counted per call. Their reads drop now; their words wait for T4's trimming (`RETURN_WORDS_PENDING = "T4"` in `tools/route_words.py`; T4 sets it to `None` and every row is strict). Measured (module-off, words/reads, previous → now): major-only 6,421/28,241 → 6,521/28,083; with retry 12,842/56,482 → 12,906/56,166; the return call alone is 136 words; defaults and all modules alike.
- T2: the D9 reader (`ui_evidence._verdict_lines`) is applied to both answers whether or not live acceptance is on: any `Usability:` line that is not a reasoned `usable` (reasonless, malformed, `limited`, `not usable`) is a veto. This never returns where the live-acceptance reader would veto; without live acceptance it only withholds a return.
- T2: "restart" is a second supervisor run on the same evidence folder: an existing `return.json` means no return launch. The unattestable-PASS fallback is recorded in `selected.json`, so a later handoff never flips back. A return *block* that fails handoff validation also falls back to the saved block.
- T2: a return answer counts only from a worker that exited 0 inside the deadline; a PASS written by a hung or failing return is no answer. The first-answer veto tests run without `ui_live_acceptance` (the reader does not depend on it); a live-acceptance project is not separately covered.
- T2: the reviewer-side half of the pre-submit check (the review question "Does your verdict match your severities and stops?") lives in the review rule files and lands with T3's phase questions; T2 ships the machine half.
- T2: the form route has no structured `stop`; `form.py report verdict` and `attest.py` name a block whose highest finding is below blocker and a pass beside a blocker, as a note on stderr, and never refuse.
- T2: the route-word fixtures under `.process-work/` were untracked (`.gitignore`); the T3 branch's fix commit is cherry-picked unchanged so both branches merge cleanly.
- T3 (implementation, smallest choices): an adapter **includes** a phase rule where its delivered words still drop (AC-2), else **names it as a read**: Claude commands include their rules; Antigravity execute includes implement (a read since code review r1) and self-check and reads the rest; the repair rule and quick's self-check are read on demand everywhere. The Copilot prompts reach the rules through the `workflow.md` section they already read. `test_phase_rules.py::CARRIES` pins which.
- T3: the rule files carry questions only, except `phase-repair`, which also carries the `ROOT-CAUSE`/`REPLAN` grammar, the step rule and the attest dry-run, because the dispatched prompt and the adapters share that text (one source).
- T3: the draft's Repair question "Which level of the fix hierarchy applies?" waits for T5, which defines the hierarchy. The draft's Review row is T1/T2 text; only its pre-submit question is added here (coordinator ruling: it lives in `review-judgment.md`, so every review carrier asks it; T2 does not add it). The rule version stays v1: the reader checks the marker, not the text, and both branches touch the file.
- T3: the dispatched quick prompt says "answer /quick's questions" instead of restating them; the worker runs `/quick`, which carries the rule.
- T3: AC-2 on phase rows — words drop strictly on all 41 rows. Reads rise on seven, where a rule became a read because including it would break the word drop: Antigravity brainstorm 761→805, plan 1704→1755, quick 761→864, execute 2041→2161, Claude execute 2041→2161 (three projects; the repair rule, now the full grammar the prompt shares). `test_route_words.py::READS_ROSE` caps them at these values; AC-2 stays open on reads for them. Rows whose only reads are overlays, kernel and mandatory rules stay equal. The Claude quick row drops from about 48k to 813 reads because its removed "need not read the whole `workflow.md` or `review-checklist.md`" sentence counted as reads of both files under the T0 convention; reported, not claimed as a saving. The workflow pointers add the phase rules as transitive reads to every row that reads `workflow.md`; the rendered workflow fell from 4431 to 4136 words (the rule duplicates and two rationale clauses), so those rows still drop. The review-judgment question adds 23 words to every review carrier; the review rows stay strictly lower.
- T3: the T0 route-word fixtures under `tests/fixtures/route-words/*/.process-work/` were hidden by `.gitignore`; T3 force-adds them so the measurement runs on a clean checkout.
- T4 (implementation, smallest choices): the supervised evidence bundle carries no output grammar: that reviewer answers JSON and is told not to run `form.py`/`attest.py`, and the handoff writes report and attest. The work binding line stays in the bundle. `review_prompt` drops the value lists the schema enforces and keeps the meanings, adding `kind`, `class`, `rule` and `at`, which only that grammar had explained.
- T4: the Surfaces skip is one clause in the checklist's own Surfaces paragraph, not in `review-judgment.md`: it reaches exactly the carriers that carry Surfaces and costs no words where Surfaces is omitted. No path heuristic; only a valid section map omits the section. With a valid map, the project's path classes still decide for a change that seeds screenshots (unchanged since the map exists); AC-7's indirect-consumer and screenshot cases are pinned without a map; with a valid map that maps neither path to Surfaces, both still lose the section (the project's map decides, as before). Design §7 says "the review rule" lets the reviewer skip: placed in the checklist instead, for the lead to confirm. AC-8's anchor script does not exist yet (T9).
- T4: the bundle grammar keeps one executable example per route (report new, evidence add, verdict, attest dry run and commit, the round argument); `gate=` points to the checklist's "Each finding, once" for its rationale. The FINDING line and the gate-imported independence tokens stay.
- T4: AC-2 is strict on every row of every group (`ENFORCED = {review, phase, refute}`; `RETURN_WORDS_PENDING = None`; `READS_ROSE` removed). The seven T3 rows whose reads rose drop because `overlays.md`, which every adapter's overlay pointer reads, lost 137 words of rationale and machine-checked restatement (761 → 624); the pointer itself stays (`test_overlays.py` pins it). The adapters T3 did not touch (commit, debug, finish, prime, report, tower) each lost a duplicate, rationale or a folded sentence (T4 rows) so their words drop too. Measured against the previous release (module-off, words/reads): supervised code review 6,421/28,241 → 5,656/28,128; major-only return 6,421/28,241 → 5,792/28,128, with retry 12,842/56,482 → 11,448/56,256; bundle-only code 6,203 → 5,843, delta 6,312 → 5,952, plan 3,310 → 3,002; Claude `/review` code 6,885 → 6,512; supervised plan 3,470 → 2,790. The smallest drops are a few words (Antigravity plan 486 → 485, P..H no-bundle 682 → 669); the review targets (−30 %) are not reached.
- T6 (implementation, smallest choices): the three dimensions and the design-quality question sit in the checklist's Surfaces section, not in `review-judgment.md`, as T4 placed the skip line there (lead confirmed): they reach exactly the carriers that carry Surfaces and cost nothing on the thin rows. Severity is not restated; Surfaces points to the judgment rule, whose BLOCKER already names a missed core goal, so a design-quality miss of a core goal's intent or reference blocks and nothing caps it at MAJOR. The usability bullets (LIVE-ACCEPT, D9, the six keys, the `Usability:` line and its vetoes) are unchanged; design quality adds no key and no grammar line.
- T6: the self-check rule is unchanged: T3 already put the first-render question ("what does your first render show against the intent, and what did you improve?") behind the existing UI condition, and the Antigravity execute row (which includes it) has a three-word margin. DoD D8 keeps its implementer sentence ("Inspect the most revealing required AFTER early; correct in scope", pinned by `test_core_docs.py`) and names the reviewer's judgment against the intent as design quality; the plan's `:110` is the D9 row on the base, which stays unchanged (veto intact); the edit sits in D8 beside it. The headless, first-render and D9-unchanged tests guard text that already held; only the three-dimension test was red first.
- T6 (AC-8, smallest choice): `tools/map_anchors.py` reads the "Protection map" section and checks each row's last column: no empty location, every named test defined, every named file present (jinja directory names and `.jinja` resolved; the row headers' `cc`, `cp`, `mrb`, `rc`, `ov` expanded), a `:line` inside the file. Prose-only locations pass and are listed on stderr for the review; `tests/test_map_anchors.py` runs it on this plan.
- T6 (release-tool leftover, smallest choice): `tools/route_words.py` carried an unused previous-tag constant, the one version string outside the release locations; it is gone. The pin (`tests/fixtures/route-words/previous.json`, `"ref"`) names the tag it measured, and `--ref` still takes any tag.
- T5 (implementation, smallest choices): the refuter's report is committed at `.process-work/reviews/<work>-refute-r<round>.md` (optionally dated; the convention `refute_rated.reports` reads). The refuter's lines are `SCENARIO <label>: HELD` / `SCENARIO <label>: CONFIRMED — <input, path, observed>`; the reviewer rates `<label>: <BLOCKER|MAJOR|MINOR> <NEW|PRE-EXISTING>`. `refute_rated.py` (new, reusing `refute_line`'s markup lead and PATTERN reader) renders `<report>.rated.md` with the original's path and digest and refuses an unrated, unknown, twice-rated or self-rated scenario; `refute_line.py` is unchanged and refuses the unrated report itself.
- T5: the supervised start binds the newest refuter report of the work's plan at the reviewed head (path, digest, CONFIRMED labels) into the stored schema (`x-refute`); one already named by a plan REFUTE line ("rated from `<path>`") is not bound again. The schema shape is unchanged (`refute` stays an array of lines; non-goal: only `stop` changes). The handoff writes the rated file and the plan record from the selected answer (B's return included) and lets both ride the attest commit; a refused attest takes both back; a restarted handoff that finds them reuses them.
- T5: `attest_evidence` counts only the plan's REFUTE record; the report's own REFUTE line is still read (`report_refute`) but never counted. Attest cannot prove a plan line came from a rated file — a hand-typed plan line still counts, as for Tier 3 before (plan-record rule unchanged; residual).
- Lead 2026-12-15 (T5): the refute requirement follows the invocation's stored schema, as B's does. An invocation launched before T5 (no `x-refute`) hands off unchanged: on gate code below Tier 3 its cross-model JSON `refute` lines still count — the handoff appends them to the plan as its record, since attest counts only that. Only new-schema invocations need the rated refuter report. Superseded by code review r2, ruling 5 (no compatibility append).
- Lead 2026-12-15 (T5, AC-2): a manifest row for the supervised gate review with its refuter report committed (`supervised:<harness>:gate-refuted`, fixture `refuted/`), compared with the previous release's gate row (`route_words.PINNED_AS`): module-off 6,436/28,241 → 5,693/28,067 (the report in the diff and the rating sentence add 45 words over the row without it). `test_route_words.py::test_t5_the_supervised_gate_review_with_its_refuter_report_drops_too`.
- T5: the Tier 2 refuter rule keeps its text and its bundle position on the bundle-only route (also on a Tier 2 delta bundle, as before); the supervised prompt carries it between the round-1 order and the judgment. The bundle names its decided tier on stderr only in `--evidence-only` mode. The refuter rule's sentences overlap the separate refuter's brief in `refute.md` (a different reader), so the outside-`rules/` check for it covers the scripts, not `refute.md`.
- T5: the fix hierarchy lives in `rules/phase-repair.md` as one question (product, test, machine check, replaced instruction, new rule last) — the one rule file Repair, Debug and MAINTAINING.md use; no separate file, because a new read on the execute adapters would break AC-2 (their reads margin was 17). The "plan that adds a rule sentence says why levels 1–4 do not apply" sentence is in MAINTAINING.md (template maintenance); for projects the hierarchy question is it. No gate.
- T5 (after self-review): every `--evidence-only` code bundle names its decided tier on stderr (`bundle-tier: <n>`); no line → no Tier 2 attack is assumed (a Tier 3 plan under `--tier 2` gets none). The trusted prompt names the refuter report's path only — its labels are branch text and stay in `x-refute` for validation. A refuter-named file that does not parse in the refuter grammar is no refute (no binding, no "REFUTE TO RATE"). The form path rides the rated file too (`--with <plan> --with <rated file>`).
- T5: AC-2 measured against the previous release (module-off, words/reads): supervised gate 6,436/28,241 → 5,648/28,067 (the fixture has no refuter report; with one bound, the `refute` sentence adds 13 words: 5,661); refuter code 8,403/26,041 → 8,016/25,894; P..H no-bundle 682 → 654. Thinnest: execute adapters' reads 2,041 → 2,038 (the hierarchy question; four rows), Antigravity plan words 486 → 485 (untouched), dispatched execute words 919 → 907. T6 edits the self-check rule those execute adapters include.
- Code review r1 (measurement, lead ruling 1): `route_words` renders each standalone harness selection (`antigravity`, `copilot`, `agents_md` alone) beside the defaults, module-off and all-modules projects. Each document-only `AGENTS.md` phase bullet is its own row: the whole file delivered, its reads followed only from that bullet and the shared text (the other bullets removed). Coverage compares full route IDs (project, harness, phase, variant) both ways, and every `prompt_for` branch must have a row.
- Code review r1 (AC-2 after the fixes, 843 rows, all strict): each `AGENTS.md` phase row 676 → 669 words; its review row 6,879 → 6,493 (code, non-UI). The tightest rows drop by one word (Antigravity plan, prime and warm execute prompts, Copilot debug); the Antigravity execute prompt dropped only after its skill left the empty-note refusal to `report.py` and the rule-4 citation to the re-read mandatory rules (814 → 812).
- Code review r1: a dispatched prompt is measured once per worker harness that loads its command (Claude and Antigravity); Copilot and `agents_md` have no dispatched worker. Residual: the always-loaded `CLAUDE.md`/`AGENTS.md` of an interactive session are not added to other rows (the same on both tags).
- Code review r1 (counting convention): a pointer under a negation ("need not read", "do not re-read", "never consult", "without reading") is no obligation; a `.md` path inside parentheses is one even without a recognized verb (a workflow or tier reference), with a section after a comma. The output schema is counted on every attempt; retries are counted on both turns (four variants per return kind).
- Code review r1 (bounded return, ruling 2): the continuation is the return rule plus a bounded answer — `verdict X, stop Y.`, one line per MAJOR (`M<n> [major] <title> (at <place>)`), the criteria lines D9 needs. `RETURN_ANSWER_WORDS = 80` in `_dispatch_codex.py`, set from the tightest row: the plan review whose return is retried carries the bounded answer twice, and at 80 its worst case still drops by 47 words against the previous release (about 100 would be the limit). A first answer over the cap is not returned and its block stands. The `major-cap` rows measure that worst case: plan 3,633 → 3,277 words (one return call), code 6,584 → 6,150 (module-off, Codex).
- Code review r1: the MAJOR ids `M1…` exist only in the continuation; the return PASS keeps a major by its title or by an `M<n>` prefix in a finding's title. No schema change.
- Code review r1 (stops, ruling 3): the supervisor captures each readable attempt's stop and D9 lines (`signals` in the receipt) before it retries. A stated stop in any attempt, first turn or return, makes the handoff attest a block with that stop; the report names it. A first turn with any captured signal is never returned.
- Code review r1 (refuter binding, ruling 6): `refute_rated.plan_reports` binds a report through `attest_evidence.work_plan` and refuses a work id that is a key of another plan at the same tree (the keys `ui_evidence.shared_plan_keys` compares). `work_plan` alone resolved a shared issue to the selected plan; `work_plan_scope` would refuse the plan's own slug too. The rated file records `refuted: base=… head=… gate_sha256=…`, where head is the commit that last wrote the report; the start refuses a report whose gate digest of base..that head differs from base..reviewed head, and attest refuses a rated file whose recorded range no longer covers the gate delta.
- Code review r1 (legacy, ruling 7): the compatibility append runs only for a previous-release PASS being handed off; each appended line ends `legacy-receipt=<invocation>`, and attest counts it only where a review report of that invocation is attested with it. Superseded by code review r2, ruling 5: the append and its tag credit are gone.

## Review round 1 — answers

| Finding | Change | Section |
|---|---|---|
| R1, S6 | Preliminary table; manifest from entry points, tested both ways; transitive reads; AC-2 strict where non-zero | Baseline, AC-2, T0 |
| R2 | Fresh verifier in the canonical rule; both instructions pinned | Design 3, AC-5 |
| R3, R4, S2 | Return inside the invocation (refined in round 2) | Design 2, AC-3, AC-4 |
| R5, S4 | Existing section map only, else a reviewer skip; indirect consumer covered | Design 7, AC-7 |
| R6, S3 | Rule placement per carrier; extractor markers; plan stops asserted | Design 1, AC-1 |
| R7 | One executable example per output route; script checks anchors only | Design 7, Protection map |
| R8, S1 | Refute triggers kept; reviewer rates unchanged IDs; `refute_line` unchanged | Design 4, AC-10 |
| S5 | Blocker rubric on all three UI dimensions | Design 8 |
| R9, S7 | First-answer study; usable→invalid is a violation; one token rule | Study A |
| R10 | B and C units and rules frozen | Studies B, C |
| R11 | Inventory corrected; body counts labelled | Current state |

## Review round 2 — answers

| Finding | Change | Section |
|---|---|---|
| R1, S2 | Explicit stop leaves the invocation interrupted: both answers kept, no attestation. A timeout or unusable return without a stop sends the original block to handoff. Tested via `dispatch.py stop` + handoff. | Design 2 outcomes, AC-3 |
| R2, S1 | Trigger: block with highest severity MAJOR, `stop: none`, no D9 block line. New `stop` field. MINOR/NIT-only blocks and D9 vetoes are never returned. First-answer stop then bare PASS never attests. | Design 2, AC-4 |
| R3 | Separate refute comes from the refuter invocation's report. Reviewer JSON alone fails the requirement. Self-refute fixture replaced by an independent case and a negative case. | Design 4, AC-10 |
| R4, S4 | Manifest seeded from shipped invocation instructions (bundle-only Claude, manual Codex, opencode, chat, `agents_md`) and dispatch branches. Return turn replayed and compared as a whole invocation. | Baseline/T0, AC-2 |
| R5, S3 | Two rule files; fixed placement table; delta has judgment + C, never the first-round order; one delivery per invocation | Design 1, AC-1 |
| R6 | Reader anchored to the controller checkout; rule files in the gate-path inventory; divergence and update tests | Design 1, AC-11 |
| R7 | Affected protections named now; code review reconciles the map against the changed sections | Protection map, AC-8 |
| R8, S5 | Same provider and model, provider-neutral continuation, first block persisted, remaining deadline, schema retry inside, no second return. Both providers tested; the harness exemption is removed from the cut list. | Design 2, AC-3, Cut list |
| R9, S6 | Pilot's correct-block rule; stops scored as in the pilot; B replay = seeded sample of ≤ 8 within the budget; the rest not measured | Study A, Budget |
| R10 | B claim scoped to first code outputs from a common plan; blind plan scoring; missing output = loss. C: four pairs listed, generation failure = technical loss, infrastructure failures separate. | Studies B, C |
| R11 | Output grammar labelled with its render inputs; repair text shared by execute and fix round | Current state 2 and 7, Design 5 |
| S7 | First-render question under UI applicability; nothing for headless projects | Design 5, AC-7 |

## Review round 3 — lead rulings

Plan review closed after this round; the code review (two rounds plus refute) is the safety net.

| Finding | Ruling | Section |
|---|---|---|
| R1 | Supervised: tier-stop and judgment rules in the trusted outer prompt, bundle = evidence; bundle-only: in the bundle. AC-1 asserts the carrier. | Design 1, AC-1 |
| R2, S1 | The existing D9 veto reader is applied to both answers. A first-answer veto means no return. A return veto selects the original block and keeps the veto in the report. Tested with live acceptance, including a reasonless line. | Design 2, AC-4 |
| S2 | A return PASS that handoff validation or the attest dry run would refuse is unusable, so the saved block is handed off (unless explicitly stopped). | Design 2, AC-4 |
| R3, S5 | Rated file (refuter report + reviewer ratings per ID, PATTERN kept, original retained) feeds the unchanged writer and plan record on both paths; reviewer-only evidence fails on both | Design 4, AC-10 |
| R4, S3 | Words and reads counted per model call (replays, return, schema retry) and summed per route. Dedupe only within one call. B measured with and without retry on both tags. The P..H report-and-attest flow is its own row. | T0 manifest, AC-2 |
| S4 | Plan-delta placement row; `--plan-review --since` in the parity test | Design 1, AC-1 |
| R5 | Map rows name entry point, condition, final reader, inapplicable sections and where duties land; T3–T6 anchored with narrow commands | Protection map, Tasks |
| R6, S7 | A held → ships. Violated or not established → fallback = previous judgment wording with C and verifier retained (owner 2026-12-16: the candidate's new verifier is removed, the previous release's verifier texts stay, see Fallback (Study A)). All checks apply to the exact candidate shipped. | Activation |
| S6 | Arms built through the actual supervised preparation path; prompt, bundle and schema frozen together; B replay reuses them | Study A |
| R7 | Oracle item IDs frozen; per-item gains and losses; any newly missed item violates that phase | Study B |
| R8 | Validation against the stored schema; B and `stop` only on the new schema; a previous-release receipt hands off unchanged | Design 2, AC-4 |

## Code review round 1 — answers

History (T9): the answer tables of code review rounds 1–3 name tests that no longer exist: those of the return and `stop` went with the Return cut, the round-1 negation test with round 2's rule. The shipped pins are in the Protection map's cut rows.

| Finding | Change | Red test |
|---|---|---|
| R1, S6 | Standalone harness renders; `AGENTS.md` phase rows with their own scope; full route-ID coverage both ways; the `AGENTS.md` review bullet trimmed | `tests/test_route_words.py::test_each_standalone_harness_selection_is_rendered` |
| R2 | Negated pointers count nothing; parenthesised references count | `tests/test_route_words.py::test_r1_negated_pointers_are_no_obligation_and_implicit_ones_are` |
| S7 | Schema per attempt; retries on both turns; bounded return with an 80-word cap; cap rows | `tests/test_route_words.py::test_the_return_turn_is_counted_per_model_call`, `tests/test_dispatch_codex.py::test_r1_ruling2_the_return_carries_only_the_bounded_majors` |
| R3, S1 | Stop-only BLOCK valid; PASS with a stop invalid; a stated stop survives every later attempt; Stop line in the report | `tests/test_dispatch_codex.py::test_r1_ruling3_a_stated_stop_survives_a_retry_that_drops_it` |
| S2, R9 | D9 lines captured from every readable attempt before a retry; live acceptance on a UI fixture | `tests/test_dispatch_codex.py::test_r1_ruling4_r9_a_return_veto_on_an_invalid_attempt_survives_live_acceptance` |
| R4, S3 | A PASS beside a rated refuter BLOCKER is unusable; a return PASS must keep each first-answer MAJOR | `tests/test_dispatch_codex.py::test_r1_ruling5_a_pass_beside_a_rated_refuter_blocker_is_unusable` |
| R5, S5 | One plan per report; refuted range in the rated file; a changed gate delta refuses reuse | `tests/test_dispatch_codex.py::test_r1_ruling6_a_report_of_an_issue_two_plans_share_binds_neither`, `tests/test_dispatch_codex.py::test_r1_ruling6_a_gate_change_after_the_report_is_not_covered_by_it` |
| R6, S4 | Legacy append for a PASS only, tagged with its invocation | `tests/test_dispatch_codex.py::test_r1_ruling7_an_old_block_then_a_new_pass_without_a_refute_is_refused` |
| R7 | The compact test-evidence question in every supervised code prompt | `tests/test_rule_parity.py::test_r1_the_test_evidence_question_rides_every_ac_prompt_whatever_the_section_map` |
| R8 | Differential test for rebuilds; each failure-class step tested | `tests/test_phase_rules.py::test_r1_the_repair_duties_ride_every_repair_carrier` |
| S8 | Quick's two questions on the finished diff too | `tests/test_phase_rules.py::test_r1_quick_asks_ownership_and_untrusted_input_on_the_finished_diff` |

## Code review round 2 — answers

| Finding | Change | Red test |
|---|---|---|
| R2 (refute R2) | No negation or verb heuristic: every path pointer is a read on both renders, direct forms (`Answer <path>`) included; pin regenerated from the previous release | `tests/test_route_words.py::test_r2_every_path_pointer_counts_negated_or_not_with_or_without_a_verb`, `::test_r2_the_antigravity_execute_skill_counts_its_rule_read` |
| S7 | The cap fixture's bounded answer reaches exactly `RETURN_ANSWER_WORDS` (80); the boundary is asserted; the cap rows still drop strictly | `tests/test_route_words.py::test_the_bounded_return_answer_stays_under_its_cap` |
| S5 (refute 2) | The gate digest hashes the raw git delta (modes, object IDs) at binding and attest; `refute_line.py` binds a rated file's record (`rated from`) and counts it only from beside its report; a bound record needs its readable rated file, matching report digest and refuted range | `tests/test_refute_line.py::test_r2_the_form_route_binds_its_record_to_the_rated_file`, `::test_r2_a_bound_record_gives_no_credit_after_a_gate_change_or_without_its_rated_file` (content, mode, missing rated file) |
| New 2 | `refute_rated.py --base` stores the commit, never the name | `tests/test_refute_line.py::test_r2_the_rated_base_is_a_commit_and_main_moving_on_keeps_the_reviewed_head_valid` |
| Refute 3 | Early cut: the previous-release PASS compatibility append and its invocation-tag credit removed | `tests/test_dispatch_codex.py::test_r2_ruling5_a_previous_release_pass_owes_a_fresh_refute_and_a_quoted_invocation_gives_none` |
| New 1 | A previous-release receipt (stored schema without `x-refute`) renders its gate-code attack into its report; the plan stays clean | `tests/test_dispatch_codex.py::test_r1_ruling7_a_previous_release_block_keeps_its_attack_in_its_report` |
| New 3 | The repair rule restores "no code defect: `sites: none — <reason>`", pinned on prompts and adapters | `tests/test_phase_rules.py::test_r2_a_blocker_without_a_code_defect_keeps_its_record_form_on_every_repair_carrier` |
| R9 | Live acceptance on in the integration-base commit, a synthetic pair and `LIVE-ACCEPT` record; `live.counts` asserted before the return veto | `tests/test_dispatch_codex.py::test_r1_ruling4_r9_*` (test-only; passes on the previous head too) |
| R4/S3, refute 1 and 4 (narrowed B, as relayed by the lead) | (a) no return when a refuter scenario is bound (report bound or a rating given); (b) a BLOCKER finding or rating in any readable attempt stands — no later PASS erases it, a retried PASS becomes the block carrying it; (c) each first-answer MAJOR kept one-to-one by `M<n>` plus its unchanged title (`rules/review-return.md` says so) | `tests/test_dispatch_codex.py::test_r2_owner_a_bound_refuter_scenario_is_never_returned`, `::test_r2_owner_a_blocker_in_a_return_attempt_is_never_erased`, `::test_r2_owner_a_blocker_in_a_first_attempt_turns_the_retried_pass_into_a_block`, `::test_r2_owner_majors_are_kept_one_to_one_by_id` |

Release notes (T9): an in-flight previous-release gate-code review that passes now needs a fresh refute round before it attests (fail closed; no compatibility append).

## Code review round 3 — answers

| Finding | Change | Red test |
|---|---|---|
| Review 1 / refute 1 (BLOCKER lost from the attested report) | Handoff merges every captured BLOCKER into the selected answer whatever its verdict — a PASS becomes a block, an already-BLOCK fallback or an unrelated return BLOCK gets it beside its own; deduplicated only against the selected answer's blocker findings (same title and place; a `refute` string never counts — fix check r3 ruling A); the finding's own valid place, kind, class, rule and origin kept, a place or rule with a newline or other control character is invalid and renders `-` (ruling B) | `tests/test_dispatch_codex.py::test_r3_ruling1_a_captured_blocker_rides_the_fallback_block_into_the_committed_report`, `::test_r3_ruling1_a_captured_blocker_rides_an_unrelated_return_block_too`, `::test_r3_fixcheck_a_a_refute_string_never_stands_for_the_captured_finding`, `::test_r3_fixcheck_b_a_captured_place_with_a_control_character_renders_as_none` |
| Refute R4/S3 carryover (`startswith` title match) | A kept MAJOR needs `M<n>` and its exact title (whitespace-normalised equality); `rules/review-return.md` says "id and unchanged title only" (was "… first", word-neutral) | `tests/test_dispatch_codex.py::test_r3_ruling2_a_kept_major_matches_its_exact_title` |
| Refute 3 (a label turns a MINOR into a BLOCKER) | The signal collector reads a BLOCKER rating from the rating grammar's severity (`refute_rated.RATING`), for a label of a bound CONFIRMED scenario only; no bound report, no rating capture | `tests/test_dispatch_codex.py::test_r3_ruling3_a_blocker_rating_comes_from_the_rating_grammar_of_a_bound_label` |
| Review 3 / refute 4 (return rows on a route that cannot return) | `tools/route_words.py` asks the rendered controller's `returnable()` per supervised route; return rows only where it allows a return (a release without it: every route, as pinned). The bound-report gate route gets a `schema-retry` row (two first-turn calls) on both providers, compared with the pin's same two calls (`major-only-retry`); the coverage test rejects its return rows. Strict drop holds on every row (minimum word margin 1, minimum non-zero reads margin 131) | `tests/test_route_words.py::test_r3_return_rows_follow_the_controllers_eligibility` |
| Review 4 (fallback order of the fix hierarchy) | `rules/phase-repair.md`: "Take the first applicable fix hierarchy level, in order: product, test, machine check, replaced instruction, new rule last." — pinned on the dispatched execute and fix prompts and every execute adapter; the words paid in the same rule ("a new" → "another", "those sites" → "them"; the threshold "about 300" kept, fix check r3 ruling C) so the route rows keep dropping | `tests/test_phase_rules.py::test_r1_the_repair_duties_ride_every_repair_carrier` |
| Review 2 / refute 2 (persisted `legacy-receipt=` record) | No change — lead ruling: the tag was only ever written by the unreleased intermediate commit 5518304f; no released version writes it, so no project can hold one | — |
| Fix check r3 D (case folding in the title match) | No change — lead ruling: the lower-casing predates this range; only the startswith-to-equality change is round 3's | — |

## Fix check (placement and return cut) — answers

| Finding | Ruling |
|---|---|
| BLOCKER: handoff ignores `stop` captured by receipts of the intermediate placement commit | Rejected (lead). Only an unreleased commit wrote `stop`; the previous release has no such field, so no shipped receipt carries one (same ruling as the legacy-receipt tag). |
| MAJOR: `route_words.py --compare` exits 0 on a missing pin row or a rise | Fixed: the exit status follows AC-2. |
| MAJOR: the single-family fallback instruction (`dispatch.py`) has no row | Residual, release notes: the previous release did not measure it either, so there is no pinned row to compare with. |
| MAJOR: stale `stop` usage text and return wording in the plan | Fixed. |
| MAJOR: no test for a carried veto against a clean retried PASS | Fixed: new test, mutation-checked (it fails when the carried vetoes are dropped). |

## Fix check (supervised input) — answers

| Finding | Ruling |
|---|---|
| BLOCKER: an all-HELD bound report rejects the attack the prompt asks for | Fixed: zero CONFIRMED is nothing to rate. Prompt, bundle and validator read it as the previous release did (gate code owes the attack lines). The handoff renders the all-HELD rated file from the report, never from the answer's lines, so the independent refute is recorded. New test, red before the fix. |
| BLOCKER: the bundle asks for ratings of a report the controller does not bind | Fixed: the binding decision moved to `refute_rated.bind`. The controller and the supervised bundle call it with the same plan, HEAD and fork point. A stale, foreign or all-HELD report keeps the previous release's `REFUTE WARNING`. New tests for stale and fresh reports. |
| MAJOR: the pin never renders a supervised second lens | Fixed: the `code-lens` kind (lens A's attest commit is written at render time) is pinned from the previous release's tag. The existing eight files are unchanged. Mutation-checked: deleting the `attest.py --round` instruction fails the pin. |
| MAJOR: the guide says the supervised outer prompt carries the judgment rule and C | Fixed: bundles carry the rule; the supervised one omits the weighing. Same word count. `route_words --compare` exits 0. |

Re-check: findings 1–4 fixed. New BLOCKER (a receipt written by an intermediate commit with an all-HELD binding and `refute: []` is refused at handoff after an upgrade): rejected (lead) — only unreleased commits wrote such receipts, and the refusal fails closed (no pass is attested), the same ruling as the legacy-receipt tag.
