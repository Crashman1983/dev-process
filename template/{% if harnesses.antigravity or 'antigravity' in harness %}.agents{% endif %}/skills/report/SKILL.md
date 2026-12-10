---
name: report
description: Publish a one-line lifecycle status report to the tower via report.py.
---
# /report

Overlay: read `docs/process/commands/report.local.md` first if present (`docs/process/overlays.md`).

Send one-line lifecycle updates to the tower (`docs/process/tower.md`) only on state transitions:

```
uv run scripts/process/report.py planned|pushed|review-pass|done|idle --issue N --model <id> [--note "<why>"]
uv run scripts/process/report.py blocked --class wait --issue N --model <id> --note "<what blocks and what would unblock it>"
```

Pass your concrete model id (or rely on `PROCESS_MODEL`/`PROCESS_EFFORT`). Push before reporting `pushed` (the script verifies `origin`); report `blocked` immediately with the reason; `review-pass` after attesting a clearing pass; `done` is usually written by `finish.py --apply` or the merge train.

For a `blocked` report, supply a non-empty `--note` and one `--class` value from `decision`, `form`, `red`, `wait`, `infra`, or `other`.
