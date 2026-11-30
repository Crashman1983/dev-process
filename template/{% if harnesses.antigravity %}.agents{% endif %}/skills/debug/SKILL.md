---
name: debug
description: Diagnose a bug from root cause before patching and lock the fix with a regression test.
---
# /debug

Overlay: read `docs/process/commands/debug.local.md` first if present (`docs/process/overlays.md`).

Follow `docs/process/workflow.md` (Debug) and mandatory rule 6 (`docs/process/mandatory-rules.md`): reproduce the failure first, trace the root cause in code/logs before changing anything, check sibling sites for the same failure class (`docs/process/failure-catalog.md`), write a failing regression test that proves the bug, implement the minimal fix, verify green, and commit atomically.
