# Module: github-issues

Opt-in. Runs the backlog on GitHub Issues: EARS-framed templates, a seed
helper, a documented claim workflow, and a gate over the issue links on
feature-registry stories.

## When required

Enable when GitHub Issues is the operative backlog. Which stories must carry an
issue link is the feature registry's rule (`issues.required` and
`issues.required_for` in its configuration — see the feature-registry module doc);
this gate checks the links that are there.

The gate has two independent parts. The **story** part operates on
feature-registry story files: without the `feature-registry` module (or before
the first real story exists) it is inert. The **issue-before-code** part
operates on active plans and runs whenever this module is on, independent of
the feature registry (see below).

## Prerequisites (optional)

- A GitHub repository. Set it at setup via the `github_repo` answer
  (`OWNER/REPO`) — optional; leave blank to skip existence checks.
- The `gh` CLI, authenticated (`gh auth login`). Absent → existence checks are
  skipped with a note; format is still enforced.

## The issue field

A story's issue field — `issue` in the template (illustrative story path
`docs/process/feature-registry/STORY-NNNN.json`), or the field the registry
configuration names (`issues.field`, e.g. a list `"issues": ["#412", "#413"]`)
— holds one ref or a list of refs. Each accepts three forms:

- bare `#412` — resolves against the configured `github_repo`
- cross-repo `owner/repo#412`
- URL `https://github.com/owner/repo/issues/412`

**Hard (CI fails):** a malformed ref, or a field that is neither a ref nor a
list of refs. **Soft (advisory note):** whether the issue exists — a 404 stays a
note, because the gate cannot tell a deleted issue from one the token cannot
see. The stories come from the feature registry's own loader
(`scripts/process/registry_config.py`), in whatever layout the project chose.

**Existence, batched:** the gate asks GitHub once per repository and up to 100
refs, a GraphQL query with one alias per number (`gh api graphql`, issues only,
as `gh issue view` took them) — not a call per ref, and not `gh issue list`,
which returns 30 issues by default. A missing issue is a `null` alias: "could
not confirm #N" for exactly that ref, even though `gh` then exits 1. A transport
or parse error, or a repository GitHub does not show, leaves that batch "not
checked" — a note, like every existence finding.

The rule "a `done` story needs an issue" is gone (v2.92). A project that keeps a story status
says which status needs a ref in the registry configuration
(`issues.required_for`), and the registry gate enforces it.

## Issue before code

Tier 2+ work is tracked by an issue *before* the code is written. The gate
enforces this at the active plan (`.process-work/plans/`), which already
declares its risk tier (`journal-state-plans.md`):

- **Hard (CI fails):** an active plan declaring `tier: 2` or higher that carries
  neither a valid `issue:` line (same three forms as above) nor an explicit
  `issue-waived: <reason>`. A `tier:` inside a fenced example is a quotation and
  is ignored.
- **Not enforced:** a plan without a `tier:` line (opt-in by declaration), a
  Tier 0–1 plan, or an archived plan — archived (merged) plans are the review
  gate's business, not this one's.

`issue-waived:` is the named, auditable escape for legitimately untracked work
(a throwaway spike, an offline setting). The rule is the mature-adopter
discipline "Tier 2+ needs an issue before any code", made a gate — but only
where the project has chosen to run its backlog on GitHub Issues.

## Templates

Four templates: `.github/ISSUE_TEMPLATE/feature.md`,
`.github/ISSUE_TEMPLATE/bug.md`, `.github/ISSUE_TEMPLATE/finding.md` (a
review/audit finding that needs work — see the report binding below) and
`finding-bundle.md` beside it. The
GitHub UI offers them on "New issue"; from the command line,
`gh issue create --template <template name>` starts from one, or pass the
file's body with `--body-file` after filling it in.

## Example label schema (adapt freely)

A starting point, not enforced by any gate:

- `surface:<area>` — which part of the system
- `priority:{low,med,high}`
- `type:{feature,bug,chore,finding}` (the finding template sets `type:finding`)
- `status:in-progress` — claimed and being worked (`status:{review,handoff,blocked}`
  for finer states).
- `track:<name>` — the steering track an issue belongs to, where the mandate sets
  `steering.tracks` (`optimization.md`); the steward names it on the first start.
- Bug origin, two axes (read by `process_kpis.py outcomes` when the telemetry
  module is on):
  - `cause:{regression,preexisting,unknown}` — a regression also names the
    issue that introduced it (`Introduced-by: #N`; the fix commit carries
    `Regression-of: #N`).
  - `channel:{operator,agent,monitor,other}` — who found it.

  One axis cannot do both: an owner-reported regression is `cause:regression`
  *and* `channel:operator`, and counts in the regression share and in the
  disruptive-bug outcome. Set both where the bug is filed — the agent that
  files a follow-up knows the cause, the steward session that takes the
  owner's report knows the channel; `unknown` is honest, a guess is not. The
  coverage of the two axes is itself measured (`outcomes`, "blind spot").

## Issue-before-spec

The tracking issue exists from *idea* time, not from plan time: an active
`specs/<feature>/spec.md` must carry an `issue:` line (hard) — by the time a
plan exists, the human's influence window has closed. The spec is published
to the issue as a stage snapshot (`publish_and_prune.py --stage`, speckit
module) so specification and design are readable where the human reads.

## Claim workflow

Convention, not gated — a CI gate cannot see cross-repo comments or wall-clock
cadence, so this is discipline the agents keep, not a check. Keeping it is what
makes a shared backlog legible when several efforts run at once.

1. Comment to claim, naming: **agent · branch/worktree · scope · next-update
   time**. One claimant per issue at a time.
2. Set `status:in-progress`.
3. Post a heartbeat comment on long-running work (a cadence the team agrees —
   e.g. every ~90 min of active work), so a stalled claim is visible.
4. On merge: remove `status:in-progress`, close the issue with the commit ref.

## Coordination views (read-only)

Where a human should look and steer — active claims, open PRs, issues missing
a `type:` label or EARS acceptance — is visible in the GitHub UI itself
(issue filters and the project board); review findings and follow-ups filed
outside the story flow keep the same gradeable discipline as a story: a typed
issue with EARS acceptance, while a purely informational record is exempt.
  Advisory only as a view — a triage hint, this tool never gates.

## Outbound guard

`publish_review.sh` refuses to create the issue when the report body
matches a line of `.publish-denylist` (project-owned regexes, `#`
comments) and prints the matching lines — the same guard the speckit
module's `publish_and_prune.py` applies before posting snapshots.

## Review and audit visibility

Independent reviews and audits produce the process's most valuable negative
knowledge — findings — and that knowledge belongs where the team works: in
issues, not in chat history. Three pieces:

**The report file** — `.process-work/reviews/YYYY-MM-DD-<slug>.md`, beside the
plans. Machine-readable header plus free sections:

~~~
review: sp31-product-frame        (or: audit: qa-persona)
work: #42
round: 2                          (the review round of the work, as attest counts it)
campaign: 2026-07-round-1         (optional — bundles reports of one campaign)
issue: #57                        (once published; or: publish-waived: <reason>)
campaign-issue: #50               (required when campaign: is set and published)

## Prompt      — the verbatim prompt the reviewer/auditor ran with
## Result      — verdict and summary
## Findings
FINDING sev=major action=fix issue=- gate=possible class=mechanical rule=placeholder-scan at=docs/intro.md:12 placeholder scan missed the intro
FINDING sev=minor action=follow-up issue=#61 gate=judgement story refs resolve by filename
~~~

`FINDING sev=<blocker|major|minor|nit> action=<fix|accept|follow-up>
issue=<ref|-> gate=<judgement|possible|name> [origin=<draft|fix|late>]
[kind=<knowledge-gap|requirement|implementation|test-gap|process|environment>]
[by=<reviewer family>] [class=<mechanical|testable|judgment>] [rule=<check>]
[at=<path>:<line>|<path>:<first>-<last>|<path>|->] <title>`
— `fix` was resolved within the reviewed change, `accept` is a conscious
acceptance (reason in prose), `follow-up` becomes tracked work and **must**
carry an issue ref.

`class` is **required on every blocker and major** and says what could have
caught the finding — not what kind of failure it is: `mechanical` — a static
rule over files or the diff; `testable` — a deterministic test technique
(property, mutation, fault injection, contract); `judgment` — only a reader.
A mechanical or testable finding names the check in `rule=` (one token, e.g.
`rule=mutation-of-changed-lines`). `process_kpis.py findings` counts both, so
a class that keeps coming back is seen before a reader finds it a third time.
On minors and nits `class` stays optional.

`at` is **required on every blocker and major** too and says where the defect
is at the reviewed head: `<path>:<line>`, `<path>:<first>-<last>`, the file
`<path>`, or `-` when there is no single place (something missing, a design
question). Lines count from 1; a space in a path is written `%20`. An invalid
place followed by another field is a malformed line; with no field after it,
the token begins an older report's title. `process_kpis.py rounds` (telemetry
module) reads it to tell a block on code round 1 already saw from one on new
code (#311). On minors and nits `at` stays optional.

`origin` is optional and says where the defect came from: `draft` — in the
change as first reviewed; `fix` — introduced by a fix round; `late` — in the
draft, found only in a later round. Another value is refused like any enum.
`process_kpis.py rounds` (telemetry module) counts blockers by it: many `fix`
blockers ask for regression tests and a re-check of the fixed class, many
`late` ones for a more complete round 1.

`gate` is the **ratchet field**, and it answers one question per finding:
*could a linter, type checker or gate rule have produced this?*

| value | meaning |
|---|---|
| `judgement` | no — it needed a reader. Most Tier 3 findings are this |
| `possible` | yes, but no rule exists. **The debt marker** |
| *anything else* | the name of the rule that now catches it — the ratchet closed |

`possible` is the value with money attached: that finding will be rediscovered
by a paid reader on every future change until somebody writes the rule, and
written once the rule costs nothing again, forever. The gate lists such
findings as a note and never fails on them — `gate` is self-classified, and a
hard rule on a self-classified field buys `gate=judgement` on everything
mechanical, which is data-shaped noise and worse than no field at all. A gate
name is likewise recorded, not verified: this gate does not know the gate set.
The field is optional; omitting it is not a lie, it is an un-asked question. Fenced examples are quotations
and are ignored, as everywhere — **fence the Prompt section** when it quotes
the grammar or header-like lines (`issue:`, `campaign:`), or the gate lints
the quotes as claims. A title may contain `=` (`USER_ID=1 hardcoded` is fine);
only leading `sev=`/`action=`/`issue=`/`gate=`/`origin=`/`kind=`/`by=`/`class=`/`rule=`/`at=` tokens are parsed as fields.
`by=` names the reviewer family that raised the finding, as one lower-case
word (`claude`, `codex`, …); anything else after `by=` reads as the title.
It matters where one pass carries several reviewers' findings — a Claude gate
that ran Codex as its second opinion: without it the second reviewer's share
can only be reconstructed, never counted (`process_kpis.py rounds` counts
blockers by it). A writer that knows the reviewer sets it.
`kind=` says what sort of finding it is (`knowledge-gap`: the author did not
know something that already existed); it is not the `cause:*` label of a bug
issue, which says where a bug came from.

**The publish tool** — `bash scripts/process/publish_review.sh <report.md>
[--campaign <title>]` creates the issue with the full report as body (prompt,
result, findings — full visibility); with a campaign it creates or reuses the
campaign parent issue and links the report to it (natively as a sub-issue
where the installed `gh` supports it, else as a body reference). Best-effort,
network, never a gate. Write the printed refs back into the report and commit.

**The gate binding (offline, hard):** a report with neither an `issue:` ref
nor a named `publish-waived:` reason fails — an unpublished review is
invisible review. A `follow-up` finding without an issue fails — a follow-up
nobody tracks will be forgotten. Reports sharing a `campaign:` must agree on the `campaign-issue:`
parent. A blocker or major finding the branch adds without `class=` or `at=`
fails, naming what is missing: a finding counts as added when the same report
at the fork point (the merge-base with the integration ref) does not hold it,
compared without its `issue=`, `class=`, `rule=` and `at=` fields where the
old line has none (or the same) — publishing, classifying or placing makes no
old finding new, while a second finding with an old one's title but another
place is new — and a report absent there is new as a whole. Reports already on the integration branch stay valid.
An unreadable or unborn HEAD, or a fork point git cannot read or cannot pick
(a criss-cross merge), fails too; on the integration branch itself, or in a
repository without an integration ref, nothing is new and the gate notes it.
A `blocker` finding that is merely `accept`ed is a visible note. The
gate reads files, not GitHub: whether the issue body still matches the report
stays attested, like every truthfulness claim.

## Discovered work keeps the form and the trail

A correctness or security defect already on main, or a finding the owner
explicitly directs to file in a DECISION, follows normal issue routing. A
historical AC or DoD miss on its own stays a residual. See `refute.md`,
“What happens with the findings,” for eligibility. A qualifying follow-up
is **normal work and gets the normal form** — filed through the
templates (`finding.md` / `bug.md`), with a user story
where one applies and gradeable EARS acceptance criteria. A prose dump titled
"fix stuff from review" is not a tracked follow-up. Follow-ups are grouped
by cause, one issue per cause — `refute.md` ("What happens with the
findings") owns that rule and its allowed alternative, one bundle issue per
work (`finding-bundle.md`).

Both templates carry an **Origin** section: the report or issue that surfaced
the item (`Discovered during: #N`). When an origin issue exists, **comment on
it** referencing the new issue, so the trail runs both ways — from the origin
to the follow-up and back. The linking and the
comment are convention, not gated (a CI gate cannot see issue bodies or
comments); the *templates* provide the form, and the report gate already
enforces that a `follow-up` finding carries *some* issue ref.
