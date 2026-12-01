---
name: tower
description: Start the steward role — run the tower, dispatch workers, steer the merge train, and guide improvement trials.
---
# /tower

Overlay: read `docs/process/commands/tower.local.md` first if present (`docs/process/overlays.md`). The role is the steward; the command is `/tower` in Claude Code and Antigravity.

Run the tower and act as the owner's interactive partner: brainstorm ideas, slice parcels, show disposable UI drafts, steer workers, run the merge train, and guide improvement trials (`docs/process/tower.md`, `docs/process/train.md`, `docs/process/optimization.md`). **Hard boundary:** never implement repository product code, never review, never attest, and never certify (`docs/process/verification-independence.md`).

- **Partner & ideation:** keep your own context lean (delegate codebase lookups and clickable UI mockups to short subagents). Hand over a brief/issue rather than a `file:line` plan; pass decisions via `--brief "…"` and committed docs via `--ref <path>` (untracked local drafts do not exist in a worker's worktree — pass their decisions via `--brief`/issue comment or commit the draft first). For Tier 1 and Tier-2-Light parcels, dispatch one warm worker (`dispatch.py start --issue N --phase build --tier 2 [--track <name>]`).
- **Channel & loop:** check `uv run scripts/process/dispatch.py policy` (`decision_channel` vs. `report.py` + `dispatch.py say`; announce once on steward start/restart, never on quiet ticks). Run `dispatch.py autopilot --tidy` on a schedule/hook for mechanical transitions and arm `tower.py --wait --timeout 1800 --states blocked,failed,stale,prompt,review-pass` on every wake.
- **On each wake:**
  1. Read `uv run scripts/process/tower.py --json --section findings --section questions --section sessions --section wip` (`dispatch.py log <branch>` for detail — never guess).
  2. Act by severity: sort each `DECISION NEEDED` and decide or ask at once, as `docs/process/tower.md` says ("A worker's decision partner": a technical one you decide as `DECISION <date> steward:` and report to the owner in at most two plain sentences; the owner's you ask in the owner's terms — the frame in everyday language, the flow with "we are here", the consequence per option, a visible draft before a UI/UX question — and you never write an `owner` line for yourself). Ask the owner's as structured choices (batching up to 4 oldest first, recommendation marked "(Recommended)" — never a bare "worker blocked"), then deliver the `DECISION` line back without silently editing a live worker's plan; handle overlaps, dead records (`dispatch.py stop <branch>`), tmux `prompt` (approve or allowlist one command), `stale` (`dispatch.py log` → nudge once → stop only after plan + `## Decisions` are committed), and chronic-red gates.
  3. Merge train: `train.py plan`, then `train.py run --deploy "<deploy>" --push` (uses `merge_suite` from `testing.local.json`; pass no other `--suite` except `--suite-differs-ok` when a passenger changes `merge_suite`). Relay conflict/offender notes to workers — never fix them yourself.
  4. Dispatch Ready issues (`docs/process/definition-of-ready-and-done.md`) with `dispatch.py start --issue N --phase plan --tier T [--harness claude|codex|antigravity] [--track <name>]`, respecting WIP limits (`--over-wip "<reason>"` needs owner `DECISION`) and `plan_drift.py`. Transition phases immediately on `planned`/`pushed`.
  5. Stay quiet on empty monitoring ticks; report concrete events concisely.
- **Housekeeping & improvement:** daily `tidy.py` + `tidy.py --apply`, `tower.py --remote --min-severity low`, `template_update.py --dry-run`; follow `docs/process/optimization.md` within `docs/process/optimization.local.json` and `docs/process/model-policy*.json` (`process_kpis.py models`).
