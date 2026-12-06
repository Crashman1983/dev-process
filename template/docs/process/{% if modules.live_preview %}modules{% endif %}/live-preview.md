# Module: live preview

Use a running development instance to get the owner's verdict on visible UI
changes. The usual gates still apply before merge.

## What it ships

This procedure, `docs/process/live-preview.example.json` and
`scripts/process/live.py accept`. Use the project's own start and stop
commands and keep the deadline in the session.

## Hard rules

- never a production port or production data; the data dir holds synthetic
  data only;
- only the frontend dev server may bind the LAN, and the backend binds loopback;
- no login through header trust or an auth bypass; the owner logs in through
  the login route as the synthetic user;
- no secret in a committed file;
- plain HTTP on a trusted LAN only.

The LAN frontend proxies to the backend. The backend must not treat a
request as authenticated just because it comes from loopback.

## Before

Always run the instance on the host where you performed the checklist.

1. Have a plan at any tier. Use the project's
   `docs/process/live-preview.local.json` for the checks below.
2. Check both server ports against `forbidden_ports`. The backend binds
   `127.0.0.1`. The frontend binds the LAN address, never production ports.
   Inspect both start commands and their environment. They must keep auth
   enabled and omit every header-trust or auth-bypass variable, including the
   names in `forbidden_env`.
3. Check that the resolved data directory is inside the worktree and ignored
   by Git. Check the directory and all storage targets of the seed and
   backend commands against the project's production paths in
   `forbidden_paths`. Run the seed only after verifying these targets. Then
   check that the data directory contains only synthetic data and carries
   the `synthetic.json` marker.
4. Take a base image per surface × viewport × theme under
   `.process-work/tmp/live/base/`.
5. Start with the project's commands and have the owner log in through
   the configured route as the synthetic user. The frontend command may
   warm its routes. To hold a slot in the `full` lane while the backend
   runs in the foreground, use
   `PROCESS_LANE_HERE=1 uv run scripts/process/lane.py run --lane full -- <project start command>`.
   Heavy suites, trains and merge pushes that need the held slot wait until
   the command ends. You can also stop heavy suites by hand.

## During

- Edit only the visible UI. Confirm each change individually with the
  owner. On confirmation, update the contract text or pin, add a test,
  make one commit, and write an `L<n>` line in the plan log.
- Live edits do not wait for plan review; the plan review runs in parallel.
- Keep working through a scope question → owner → plan line, without stopping the session.
- File backend, API, data, auth and migration needs as follow-ups in the
  normal process.

## Stop

Stop on completion, a pause, an owner question that blocks work without an
active dialogue, or the `deadline_minutes` deadline. The agent tracks the
deadline. Use the configured stop command or interrupt the foreground
commands when `stop` is null. Check that each configured port is free.
Report any leftover listener and leave it running.

## Final checklist

1. Stop the instance.
2. Answer the parallel plan review. Give each finding a disposition.
3. Finish the UI work and commit it, including red proofs, lint and type
   fixes, frontend tests and visual baselines. Merge the integration
   branch now if the work needs a newer fork point. If the record would go
   at the end of a plan that lacks a final newline, add and commit the
   newline in this step.
4. Commit the final pairs with their D8 names and the stress fixture.
5. For the last look, start the instance on this head, let the owner look,
   and stop the instance.
6. Write the record using the work id and the owner's actual words. Keep
   the emitted line for the check after the commit. The following
   example assumes a shell that supports command substitution. Set
   `work` to the attest work id, `plan` to its repository-relative
   plan path and `words` to the owner's verbatim words first.

   ```sh
   expected_line=$(uv run scripts/process/live.py accept --work "$work" --plan "$plan" --words="$words") &&
     git commit --only -m "docs(plan): live acceptance" -- "$plan" &&
     uv run scripts/process/live.py accept --check --work "$work" --plan "$plan" --expected-line="$expected_line"
   ```

   If the commit fails, address the hook failure before checking. Use the
   check's diagnostic to resolve any problem. If the saved line is empty
   or truncated, pass the exact line `accept` printed. For an invalid
   record, the check suggests a revert only when the checked commit changes
   just the plan. If the commit also changes other files, split the record
   into its own commit.
   Git cannot verify that the owner said the words.
7. Run the refute where the tier requires it. Build the review bundle at the
   reviewed head, run one cross-family code review, attest and use the
   normal merge route. The reviewer judges only the invisible side when
   the bundle shows the record counting. Otherwise the reviewer writes
   the normal usability block.

A non-UI fix can keep the record while the review fork is still an
ancestor of `head=` and the judged images are unchanged. A backend-only
integration merge can also keep it when both forks have the same committed
UI policy and opt-in, the UI and judged after images are unchanged, and the
original review range has no outstanding usability veto. A rebase or
cherry-pick, a change to a judged after image, or a UI-path change voids the
record. The record reader also refuses changed submodule pointers or symlinks
in the record commit or between `head=` and the tree it checks. Carry across
a moved fork also requires ordinary tracked files for the UI and judged after
images. If the record is refused, repeat steps 3–6 with a fresh owner look or
have the reviewer write the normal usability block.

Without a declared design contract, everything outside `.process-work/` and `docs/` counts as UI.

## Honesty rule

> The acceptance record is written only on the owner's real word in this
> session, the same rule as `DECISION … owner:` lines. An agent never writes
> it from a summary, an earlier session or its own reading of a screenshot.

## Opt-in and daily check

- Enable `modules.live_preview` in the complete module map when updating
  the template.
- Once the updated scripts are on the integration branch and in every train
  and gate checkout, copy the example to
  `docs/process/live-preview.local.json` and fill in the project's values in
  a separate project commit. The checklist uses this file. Scripts ignore
  it in this release, and a later release may change its schema.
- Add `/.process-work/live/` and `/.process-work/tmp/` to the project's
  `.gitignore` if they lack ignore coverage. Verify both probes appear
  in the output of the following command and that neither location has
  tracked files.

  ```sh
  git check-ignore .process-work/live/data-synthetic/synthetic.json .process-work/tmp/live/base/probe.png
  git ls-files -- .process-work/live/ .process-work/tmp/
  ```

- In its own commit on the integration branch, set
  `"ui_live_acceptance": true` in `docs/process/testing.local.json`. A work's
  fork point must contain that opt-in. With the key on, the steward runs
  `uv run scripts/process/ui_evidence.py today` daily, adding
  `--url <tower URL>` when Tower UI runs. Send any non-empty output to the owner.
  Only after sending, run `uv run scripts/process/ui_evidence.py today --mark`
  to acknowledge the batch.

For a stacked branch, wait until the base merges before final review.
If the work needs a newer fork point, merge the integration branch in
step 3 before the last owner look in step 5. Repeat steps 3–6 if the
record is refused. Carry across a moved fork follows the checks above
(#520). Stacked review binding is tracked in #455.
