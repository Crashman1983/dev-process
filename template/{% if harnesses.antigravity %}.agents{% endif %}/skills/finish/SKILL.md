---
name: finish
description: Verify gates, archive plans, and hand off or merge a completed branch cleanly.
---
# /finish

Overlay: read `docs/process/commands/finish.local.md` first if present (`docs/process/overlays.md`).

Close a completed branch through `uv run scripts/process/finish.py` (`docs/process/commits.md`, Merging; `docs/process/testing.md`):

- Run `uv run scripts/process/finish.py` first for a read-only verdict (`READY` vs. `BLOCKED`). Never merge around `BLOCKED` (missing clearing `REVIEW` pass or red gates).
- Run `uv run scripts/process/finish.py --apply --tests` (uses `merge_suite` from `testing.local.json`) to execute the deterministic tail in order: optional `COST` commit, plan archive commit, rebase, merge, and branch cleanup.
- On repos using a merge train (`docs/process/train.md`), hand off after clearing `/review` via `uv run scripts/process/report.py review-pass --issue N` rather than merging directly to `main`.
