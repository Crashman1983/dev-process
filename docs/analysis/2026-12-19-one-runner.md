# One runner · every phase starts through one launch seam

Release plan (umbrella), 2026-12-19. Status: **plan only**. This document authorizes no implementation, model run or release.

- **Base:** main after the previous release, the prove-or-remove release (integration head `de309478`).
- **Tier:** 3, because it changes the dispatcher's launch path, the Codex supervisor and the chain.
- **Route:** per [MAINTAINING.md, "Weg einer Änderung"](../../MAINTAINING.md#weg-einer-änderung). The route holds for each part plan:
  - Codex plan review in a fresh session, at most 2 rounds.
  - Refute before the first code round.
  - Codex code review in a fresh session, at most 3 rounds.
  - Claude builds and fixes.

This umbrella fixes only three things: the scope, the streams with their file ownership, and the rules that hold for every stream. The design lives in the four stream plans:

| Stream | Plan | Owns |
|---|---|---|
| L · Launch seam | [2026-12-19-v137-seam.md](2026-12-19-v137-seam.md) | `dispatch.py` `_start` from the argv build to the record write, `_fallback_launch`, `_spawn_mark`, `_write_record`; the new `LaunchSpec` and `launch()` |
| R · Launchers | [2026-12-19-v137-launchers.md](2026-12-19-v137-launchers.md) | after L: the launcher registry, `load_policy` and `_cell` schema, `phase_policy`, the `dispatch policy` print, `_dispatch_codex.py` `executable`/`launch`/`supervise` |
| K · Codex carry and activity | [2026-12-19-v137-codex.md](2026-12-19-v137-codex.md) | `carried_harness`, `_chain_queue`, `_chain_handoff`, `review_block_fix`, `owner_questions.py` veto return, the queue entry fields (`_valid_entry`, `_INTENT_*`, `queue_add`), `effort_defaults` in the Codex policy, `last_output`, `list_sessions`, `show_log`, `tower.quiet_too_long` |
| W · Continue | [2026-12-19-v137-continue.md](2026-12-19-v137-continue.md) | after L and K's carry fields: `_start` admission before the argv build for `continue_of`, the resume argv per launcher, the session id capture |

## Goal

Every model session for phase X with model Y starts through one function, chosen by the policy. Claude, Codex and Antigravity are entries behind it, and a project can add its own by configuration. The Codex gaps close on that seam: class, harness and effort survive every hand-over, activity shows from every stream, and the user's own Codex configuration no longer leaks into a phase. On top of the seam, a phase may continue the author's session instead of starting a fresh one, opt-in and measured.

## Owner's scope (as given)

DECISION 2026-12-19 owner: "Fokussieren (Empfohlen)": #382, #284 and #558 move from the previous release to this one. This is a roadmap deviation of the previous release and is named in its notes.
DECISION 2026-12-19 owner: "4 gleichzeitig (Empfohlen)": up to four implementers build at once, one per stream. The lead throttles to two if the host or the disk quota gets tight.
DECISION 2026-12-19 owner: "Arbeite autonom die 136 und 137": the lead runs this release end to end; at a cap the lead takes the recommended option and records it as a lead decision.
DECISION 2026-12-19 owner: class 3 "Blocker mit rotem Test" → "Erst als Pflichtfeld (Empfohlen)" — a required field first; the hard rule was to be decided in this release, on data (see the lead decision below).
DECISION 2026-12-19 owner: #378 "Nicht jetzt, weiter messen (Empfohlen)".

## Non-goals

- No change to which model or harness a phase uses with every flag off. The launcher registry reproduces today's argv byte for byte.
- No remote continue. A remote route has no checkout pin.
- No new always-on duty. Everything that changes a decision is opt-in, one flag per mechanism.

## Rules for every stream

1. **Fail closed.** With every flag off, decisions and argv equal the base exactly. Visibility may be always on.
2. **Invariants carry over.** I1–I5 of the autopilot release stay true. In particular every launch keeps the pre-spawn veto recheck; L moves it into `launch()`, it does not remove it.
3. **Contract first.** L lands alone as a pure refactor, its own draft PR, green on CI and merged into the integration branch before R and W fork. K's parts outside the spawn region run in parallel from the start; K's approval selection in `_dispatch_codex.py` waits for R.
4. **One owner per hot region.** A region in the table above is edited only by its stream. Each stream writes its own new test file; `tests/test_dispatch.py` is a hot file and gets no new tests.
5. **Triage as in the previous release.** A plan or code finding enters only if it meets the owner's BLOCKER definition: regression, false green, false certificate, data loss, lost veto or stop, or a missed core goal. Everything else is a residual.
6. **Cut rule.** A stream item that leaks in code review twice, or reaches the code cap, is cut by the lead and rolled to the next release. The cut is a lead decision, recorded in the stream's plan and named in the release notes.
7. **Tests.** Locally, only the narrow tests a change needs run, with `-n 2` and an own basetemp under the scratchpad that is deleted afterwards. The wide selection runs in the stream's draft PR on CI. The integration branch runs the full suite on CI.

## Seams

| Seam | Owner | Rule for the others |
|---|---|---|
| `LaunchSpec`, `launch()` | L | R adds launcher entries behind it; W adds the resume argv through a launcher hook; neither edits `launch()` itself |
| Record fields `launcher`, `session_id`, `handle` | L adds them (null unless known) | R fills `launcher`; W fills `session_id` |
| `_dispatch_codex.py` | R | K's approval selection and stderr read-side, W's resume shape land through R's functions after R merges |
| Queue entry fields | K | R and W add their fields through K's validator |
| `docs/process/mechanisms.json` | lead | the entries of all streams land in one integration commit after all streams merged |
| `tower.py` | K | others add rows to the findings list only |

## Rolled again

Each item below was rolled by the lead in the previous release and stays rolled here, because it collides with nothing in this theme and needs its own design: the tier floor (#275), content-scoped gates (#369), the `finish` merge fallback (#536), #537, receipt binding to the environment, the `via=` finding token, the automatic cold-start launch, the plan-block and conflict repair rows, the remote pin check for a review repair, the direct `uv run pytest` form for quarantine. Each is named in the release notes as a roadmap deviation.

## Integration

- **Branches.** `integ/v2.137` is created from main once the previous release is merged. Each stream works on `impl/v2.137-<stream>` from that branch, with its own draft PR to `integ/v2.137`.
- **Merge order.** L first, then K's parallel parts, then R, then W.
- **Release preflight** as in MAINTAINING.md: PR CI, the renders and their gates, and a copier update from the previous tag.
- **Release notes** are drafted while the streams build.

## Decisions

The owner's decisions are listed in the scope section above. Lead decisions follow here as they are taken.

DECISION 2026-12-19 lead: the new policy concept is named `launcher`, because `runner` already means `detached` or `tmux` in the policy and in the record.
DECISION 2026-12-19 lead: the class-3 hard rule for the blocker field is not decided in this release; the field shipped in the previous release and no 14-day data window exists yet. It stays a required field; the decision moves to the release after the first window closes. Named in the release notes.
DECISION 2026-12-19 lead: #378 stays unbuilt; red trains and search time keep being measured.
DECISION 2026-12-19 lead: #284 AC-1/2 (packet binding) is built only if it fits K or W after L merges; otherwise it is cut under the cut rule and named.
DECISION 2026-12-19 lead: K may edit `effective_effort` and its call in `_start` admission (no stream owns them), and the drain's veto replacement in `_launch_gate`; the model and effort override flags of #284 AC-3 are not built.
DECISION 2026-12-19 lead: W covers claude and codex; agy continue is cut (its id comes only from `-p` JSON output and its plan and execute run interactive in tmux).
DECISION 2026-12-19 lead: K2 (#284 AC-3 harness and class carry) is cut at K's plan cap and rolled to the next release; named in the release notes. W therefore owns the chain and queue carry of its own `continue_of` field (K still owns the queue validator; W adds its field through it).
DECISION 2026-12-19 lead: stream L's plan closed at its cap with lead fixes; R6 (exit-code report for detached and tmux runs and its wrapper stop) is cut from R at R's plan review round 1 and rolled.
