# Route-word fixtures

Synthetic inputs for `tools/route_words.py`. Each directory is overlaid on a
rendered project; `base/` is the main branch, every other directory is one
commit on its own branch (`delta/` and `post-pass/` follow `non-ui/`,
`plan-delta/` follows `plan/`). `previous.json` pins the values measured on
the previous release's render; the test compares the working tree against it.

`supervised-input/` holds the previous release's supervised review input (the
trusted prompt and the `--supervised` bundle of a Tier 2 code review, a
gate-code review with and without its refuter's report, and a plan review),
rendered on these fixtures and masked; `tests/test_supervised_input.py`
compares the working tree with it. Regenerate it from the previous release's
tag with `uv run tools/route_words.py --ref <tag> --supervised-input`.
