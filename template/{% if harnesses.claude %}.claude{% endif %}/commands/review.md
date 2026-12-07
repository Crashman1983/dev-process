---
---

# /review

Overlay: read `docs/process/commands/review.local.md` first if present (`docs/process/overlays.md`).

Run the independent merge review (`docs/process/workflow.md`, Review; `docs/process/risk-tiers.md`; `docs/process/verification-independence.md`). Re-read `docs/process/kernel.md`, `docs/process/mandatory-rules.md`, `docs/process/review-checklist.md`, and `docs/process/review.local.md` if present.

- **Bundle & mechanics first:** run mechanical checks first (the gate suite runs as preflight), then build the read-only bundle:
  `python scripts/process/make_review_bundle.py -o .process-work/reviews/<slug>.bundle.md` (add `--work <id>` for one work on a branch carrying several, and `--since <last-reviewed-head>` for round 2+). Bundle warns above 30 files / 1,500 lines (`PROCESS_REVIEW_MAX_FILES`/`_LINES`). For UI stories, inspect the **UI evidence** before/after pair and consumer blast radius, and write the UX block the bundle's USABILITY section asks for — whole screen before delta, one `Usability:` verdict (`docs/process/review-checklist.md`, DoD D9).
- **What to judge:** check plan decisions first (**Plan decides:** lines), then code questions, failure classes, and single-owner rules (a differential test blocks when its result meets the canonical scale. Keep the `DECISION` for a deliberate second owner). Keep lenses concise (~400 words, worst first, every finding citing rule/spec/scenario). For cross-model Tier 2 gate-code reviews, give the reviewer the refuter brief (`docs/process/refute.md`); single-family gate-code reviews require a `REFUTE` (or `skipped refute`) line in the plan — committed before the bundle, or appended after the plan's last line and attested with `--with <plan>`.
- **Verify every block & frame the report:** state the feature contract in one sentence after the header, put process ideas under their own heading, verify every blocking finding with a fresh subagent against [What blocks, and when the rounds stop](docs/process/verification-independence.md#what-blocks-and-when-the-rounds-stop), including its score threshold of 80, and end with two-line **Merge danger** (one-way vs. two-way door + blast radius).
- **Full acceptance trace (Tier 3, gate code or missing light evidence):** list `AC-<n>: <test-path>::<test-name>` (a test that genuinely fails when the behaviour breaks) or `AC-<n>: unproven` (`attest.py` refuses missing, absent-at-head, or skipped tests). After a pass, a fix's report may carry the passed report's lines with a header `carries: <its path>` and name only what the fix touched (`verification-independence.md`, "A fix after a pass").
- **Light Tier 2 code evidence:** for product code with a matching unscoped local merge certificate, write one independent report with visible `work: <id>`, `review: pass` (or `verdict: pass`) and `artifact: base=<sha> head=<sha>` before its first blank line. Record what you observed below the header. Use `test_select.py run --class merge --certify` at the reviewed head. AC lines are optional on this route. Any test you name must exist and run.
- **Post-pass Tier 2 fix:** follow verification-independence.md, “Tier 2 post-pass delta,” for an eligible P..H review with a fresh certificate.
- **Round economy & cap:** batch all fixes per round; keep the same reviewer lens set across delta rounds; on round 2+, verify `ROOT-CAUSE` where owed (and `REPLAN` from block 2; a fresh session fixes after two blocks; a `FIX-PASS WARNING` >300 LOC asks to attack sibling paths) and ask for a full bundle if a fix changed a contract, architecture, or risk scope. After 3 blocking code reviews, the owner records `DECISION <date> owner: round-cap work=<id> …` once (`docs/process/verification-independence.md`).
- **Attest & report (never edit journal lines by hand):**
  ```
  python scripts/process/attest.py --work <id> --tier <n> --reviewer <id> \
    --model <model-id> --independence bundle,non-implementing[,cross-model] \
    --verdict pass|block --bundle .process-work/reviews/<slug>.bundle.md \
    --commit --with .process-work/reviews/<report>.md   # [--plan-review: appends -plan, pass the plain id] [--exception "<why>"]
  ```
  Every Tier 2+ review commits its `.process-work/reviews/` report (`FINDING sev=… action=… issue=…`, with `class=` and `at=<path>:<line>` on every blocker and major) together with the `REVIEW` line. Push only your own branch, never main (`merge_route.py` blocks pushes to `main` from review sessions). On a clearing pass, run `uv run scripts/process/report.py review-pass --issue N` (`docs/process/train.md`).
