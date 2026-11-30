---
name: commit
description: Stage and create an atomic conventional commit following docs/process/commits.md.
---
# /commit

Overlay: read `docs/process/commands/commit.local.md` first if present (`docs/process/overlays.md`).

Create one atomic conventional commit (`docs/process/commits.md`): inspect `git status` and `git diff`, stage only files belonging to this logical change, verify tests/gates for the touched behaviour, and commit with a clear `<type>(<scope>): <summary>` message. Never bundle unrelated changes or amend published history.
