---
name: Finding follow-ups bundle
about: The follow-ups of one work in one issue, one checklist item per cause — an allowed alternative to one issue per cause
labels: type:finding
---

<!-- One bundle per work, never per finding. A cause for another owner or
surface, another tier, or a lead item that must not wait keeps its own issue
(`finding.md`). A small finding fixed on the branch is not a follow-up. -->

## Origin

- Source: <the review/audit report (path or issue #N) that surfaced these>
- Work: <the issue/story being worked when they surfaced>
- Discovered during: <#N>

<Link this issue back: comment on the origin issue so the trail runs both ways.>

## Checklist

One item per cause, named once, with the findings it explains. Group the
items by owner. Under each item write one acceptance criterion in an EARS
pattern, so it is gradeable. Mark the one item to take first `**Lead item**`.

### Owner: <owner or surface>

- [ ] **Lead item** — <cause> — findings: <FINDING titles, verbatim> — severity: <blocker|major|minor|nit>
  When <trigger>, the system shall <response>.
- [ ] <cause> — findings: <FINDING titles, verbatim> — severity: <…>
  If <unwanted condition>, then the system shall <response>.

### Owner: <owner or surface>

- [ ] <cause> — findings: <FINDING titles, verbatim> — severity: <…>
  When <trigger>, the system shall <response>.

## Scope

<In scope / explicitly out of scope — keep it the findings, not a rewrite.>
