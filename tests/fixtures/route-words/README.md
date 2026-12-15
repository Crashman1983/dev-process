# Route-word fixtures

Synthetic inputs for `tools/route_words.py`. Each directory is overlaid on a
rendered project; `base/` is the main branch, every other directory is one
commit on its own branch (`delta/` and `post-pass/` follow `non-ui/`,
`plan-delta/` follows `plan/`). `previous.json` pins the values measured on
the previous release's render; the test compares the working tree against it.
