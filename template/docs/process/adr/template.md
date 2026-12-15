# ADR-NNNN: <title>

## Status

Proposed | Accepted | Superseded by ADR-MMMM | Deprecated | Rejected

## Type

architecture | product | process | invariant

Choose one type: `architecture` (structure, boundaries, technology),
`product` (scope, positioning, deliberate non-goals), `process` (team
workflow), or `invariant` (behaviour spanning features without a single
spec). An invariant names its result, owner and distinguishing case: the
delivery writer leaves one write after a same-ID retry, two after two IDs with
identical bytes; the move command preserves file identity, replacement
changes it. Once Accepted, `## Test` names a table/property test for the whole
rule; criteria and transitions that touch the rule cite this record and reuse
that test. Record an invariant on the third fix of the same behaviour
(`workflow.md`, Debug).

## Intent

keep | change-planned | tolerated

Endorsement, independent of lifecycle status. `keep` = deliberately endorsed;
`change-planned` = current reality, migration intended (link the follow-up);
`tolerated` = accepted debt, not endorsed, no active migration.

Exactly one Intent per record. A decision that cannot take a single Intent —
part `keep`, part `change-planned` — is more than one decision: split it. The
single value is the forcing function for one-decision-per-record; it is not a
state to blend.

## Context

What forces are at play — technical, product, organizational? What makes this decision
necessary now? State the constraints, not the solution.

## Decision

The choice, in the active voice: "We will …". One decision per ADR.

## Consequences

What becomes easier and what becomes harder as a result. Include follow-up work and
the trade-offs accepted.
