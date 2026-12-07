# Process risk register

Use the register to see accepted risks that still apply to merged work.
It is computed from one local commit whenever you read it. Its findings
are advisory and have no effect on reviews, issue creation, dispatch,
boarding, or deploy decisions.

## Records and IDs

| Committed source | Entry | ID suffix |
| --- | --- | --- |
| Direct archived plan or `specs/<slug>/plan.md` | Each top-level list item under a level-two or deeper heading beginning with “Residual” | Its leading label, such as `R1` or `AC-3`. Legacy items without a label get a hash of the normalized item text. |
| Same plans | `residual <label>: <reason>` in a `REFUTE work=… round=…:` summary | `r<round>-<label>` |
| Same plans | `DoD-deviation:` record, except a `continues` directive | `dod-` and a hash of the normalized payload |
| Direct review report in `.process-work/reviews` | Structured `FINDING … action=accept` | `f-` and a hash of the normalized title and original `at=` token |

The plan key or report stem precedes the suffix, for example
`2026-01-03-export:R1`. The Spec Kit plan uses its directory slug
and keeps that key when copied unchanged into the archive. Fenced
examples and HTML comments are ignored. Duplicate IDs in the same file
are combined. Use the source path shown by the register to distinguish
records with the same ID in different files.

Start a new residual list item with a stable label. Add optional
`[production]`, `[data]`, or `[security]` tags and backticked paths such as
`src/<name>.py` or `src/<directory>/`. Put this metadata in the item, REFUTE
reason, or FINDING title. A FINDING's `at=` location also supplies a path.
For a DoD deviation, place the metadata after the directive and issue
references, in the reason following the em dash.

```markdown
## Residuals

- **R1** [data] An export can wait for the next reconciliation in `src/export.py`.

DoD-deviation: open AC-3 of #51 — [data] Export validation in `src/export.py` follows.
```

A later archived or spec plan can close a unique risk from another source
using `Closes-risk: <id>[, <id>…] [— <why>]`. IDs are case-insensitive.
Use `list` to see malformed, unknown, self, and ambiguous close declarations.
Tidy preserves old archived plans and review reports that contain a risk
or a close, including after closure. It uses local `HEAD` and keeps the
archive and report candidates if it cannot complete that scan.

## Views

- `uv run scripts/process/risks.py list [--files F …] [--json]` shows open
  IDs, tags, paths, source records, and unmatched closes. File filters
  match exact paths, risk-directory prefixes ending in `/`, and bare
  filenames. Use this lookup with the paths from an unchanged
  continuation plan.
- Execute briefs use the pinned integration-to-tip three-dot diff and
  backticked paths from changed active or spec plans at the execute tip.
  Deleted files can match. The advisory is capped and a failed read
  adds a short warning.
- Text, JSON, and browser tower views show the register's open count.
  The browser header shows loading until the first slow result and
  unknown when a refresh fails.
- `uv run scripts/process/risks.py deploy [--ref R]` lists only open
  production, data, and security risks and gives a count for the
  unclassified entries. `train.py plan` uses that same view with its
  pinned integration base. Active plans and candidate changes are
  outside the preview, so the deploy-wide risk total is unknown. The
  steward shares the scoped preview or its unknown status with the
  owner before invoking the deploy run.

By default, the views prefer local copies of remote default branches,
their local counterparts, then origin/main, origin/master, main, and
master. All register reads use local Git objects. An unavailable ref,
incomplete object read, ambiguous Markdown, or Git without
`--no-lazy-fetch` yields unknown without a count. An empty complete scan
has a count of zero in its scope. CLI reads exit zero on unknown and put
the diagnostic on stderr. JSON `list` gives a null risk list on unknown.
