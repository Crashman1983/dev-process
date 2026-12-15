---
name: quick
description: Run the streamlined Tier 0/1 quick flow with a targeted test and atomic commit.
---
# /quick

Overlay: read `docs/process/commands/quick.local.md` first if present (`docs/process/overlays.md`).

Use the Tier 0/1 shortcut (`docs/process/workflow.md`, Quick; `docs/process/risk-tiers.md`) for small, isolated changes without a plan file. Before editing, work through `docs/process/rules/phase-quick.md`; before finishing, `docs/process/rules/phase-self-check.md`. Name the risk; add a test for Tier 1 and a `scripts/process/news.py new` fragment (`docs/process/news.md`) if user-visible. Escalate to `/plan` as soon as persistence, auth, contracts, external integrations, cross-component dependencies, design choices, or parallel subagents enter scope. A UI change (DoD D8, any tier) commits a before/after pair under `.process-work/reviews/<branch-leaf>/` (`before-`/`after-<story>-<viewport>-<theme>.png`) or a commit line `ui-check: n/a — <reason>`, and judges it in a commit line `usability: usable — <reasons>` at or after the last UI change (the six keys of `review-checklist.md`, DoD D9; `limited` or `not usable` blocks); `uv run scripts/process/ui_evidence.py check` shows what the merge will ask.
