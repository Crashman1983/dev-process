---
name: Bug
about: A defect — observed vs. expected, with a gradeable fix criterion
labels: type:bug
---

## Summary

<One sentence: what is wrong.>

## Origin (when discovered mid-work)

- Discovered during: <the issue/story/plan being worked when this surfaced, #N — or 'standalone'>
- Introduced-by: <#N for the delivered issue that caused the defect, or 'unknown'>
- Duplicate-of: <#N for the original bug, or leave blank>
- Set the cause label (`cause:regression`, `cause:preexisting` or `cause:unknown`), the finder
  (`channel:operator`, `channel:agent`, `channel:monitor` or `channel:other`) and the severity
  (`severity:critical`, `severity:major` or `severity:minor`). The fix commit for a regression
  carries `Regression-of: #N`. An owner-reported regression carries `cause:regression` and
  `channel:operator`.

<When an origin issue exists, comment on it referencing this bug so the trail
runs both ways; keep the current change focused and fix the bug here.>

## Steps to reproduce

1. <step>
2. <step>

## Expected vs. actual

- Expected: <what should happen>
- Actual: <what happens>

## Acceptance criteria (EARS)

- When <the reproduction steps run>, the system shall <expected behaviour>.

## Scope / notes

<Root-cause hypothesis, affected area, out-of-scope follow-ups.>
