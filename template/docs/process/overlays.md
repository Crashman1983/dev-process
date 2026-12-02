# Overlays: project notes on template docs

The template owns its docs and commands; a template update replaces them. A
project that edits one owns a merge conflict on every update, and its edit
silently stops matching when the template changes the rule next to it. An
overlay keeps the project's word apart from the template's and makes the
mismatch visible.

## Where an overlay lives

- a doc `docs/process/<name>.md` → `docs/process/<name>.local.md`
- a module doc `docs/process/modules/<name>.md` → `docs/process/modules/<name>.local.md`
- a command `.claude/commands/<name>.md` (or another harness's) →
  `docs/process/commands/<name>.local.md` — never next to the command, where the
  harness would load it as a command of its own

The template never ships, renders or overwrites a `*.local.*` file. Data
overlays (`model-policy.local.json`, `testing.local.json`, `gates.local.json`,
`feature-registry.local.json`) are laid over their file by the scripts that read
them; this page is about the prose ones.

## What an overlay says

Its head names the template file; each anchor line names a section it builds on:

```
overlay-of: docs/process/testing.md
extends: "## Stages" @new
replaces: "### Lanes" @new

## Our stages
…the project's text…
```

- `extends` — the overlay adds to the section; the section still holds.
- `replaces` — the overlay sets a rule of its own in place of the section's;
  say which rule and why, so a reader of both knows which one binds here (the
  overlay does, in this project).
- `@new` until checked; `python3 scripts/process/check_overlays.py --stamp
  <overlay>` writes the hash of each section as it reads now. Stamp only after
  reading the section and the overlay side by side.

Sessions read the overlay with its file: every command opens by sending the
session to its own overlay (`docs/process/commands/<name>.local.md`) and to
the overlays beside the docs it names, and the session context after a
compaction or resume (`rehydrate.py`) lists every overlay next to its template
file. The kernel (`docs/process/kernel.md`) takes no overlay: it is copied
byte for byte into the anchors, so a project that must change it keeps its
own copy (`.process-owned`) and the gate refuses an overlay of it.

Anchor the narrowest heading that holds what the overlay builds on: a
section's hash covers its subsections, so an anchor on a top-level heading
turns red on every edit anywhere below it — and a gate that is always red
gets stamped without reading.

A section starts at a heading a reader of the rendered doc sees: an ATX
heading (`## X`, up to three spaces in) outside code blocks and HTML comments
(`scripts/process/markdown_read.py`, the one reader of headings for every
gate). A heading inside a list item, a block quote or a raw HTML block, and a
setext heading, starts none. A template file that could read two ways — a
fence inside a comment, a closing fence with text after it, a line separator
character — turns the gate red instead of hashing a guess.

## The check: does a central change still fit?

The `overlays` gate (core, always on) re-reads every anchor:

- **section gone** (renamed or removed by the template) → red: a breaking
  change; re-home the anchor to the section that now carries the rule, or
  delete the overlay when the template now covers it.
- **section changed** since the stamp → red: a possible breaking change. Read
  the new section and the overlay: still compatible — re-stamp; contradicted —
  adjust the overlay (or drop a `replaces` the template now makes obsolete),
  then re-stamp; the template got it wrong — raise it upstream.
- **template file gone**, **no anchor**, **unstamped** → red, with the way out.
- **retired overlay name** → red: the template no longer reads the file
  (`docs/process/commands/steward.local.md` since the steward starts as
  `/tower`), so its rules would be dropped without a word. The gate names the
  `git mv` to the new name and the head to set; it neither checks nor stamps
  the old file, and the session rehydration does not load it.

`template_update.py` runs the same check right after an update and lists the
overlays to re-check, so the update commit carries the re-stamped overlays and
the gate stays green. Honest boundary: the gate sees that anchored text
changed, not whether the change contradicts the overlay — that judgment is the
re-check, by someone who reads both.

## On the template side

A release that changes, renames or removes a section of a template doc or
command names it in its CHANGELOG entry (the template's release tool lists
them against the previous release and refuses an entry that does not), so an
adopter knows before the update which overlays will need a re-check.
