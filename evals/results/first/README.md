# The first scoring of the routing splits

`routing_dev.json`, `routing_test.json` and `routing_fresh.json` in this folder are the
retrieval results of the rules as they stood when `test` and `fresh` were scored for the
first time (2026-11-28): the only scoring of those two splits that counts as held out. See
"What held out means here" in [../../README.md](../../README.md).

These three files were written again on 2026-12-02 (UTC, as `meta.generated_at` in each
file records it). The originals were untracked and were
overwritten when every result file was regenerated for version 0.3.0. They were reproduced
by running `ucli bench routing` from a frozen copy of the code as it was at the first
scoring (that copy is not in this repository's history yet), against a graph built with
that code, and the pack hit and pack complete rates of the router and of the strongest
baseline match the first scoring's published numbers on all three splits to three
decimals. The `produced_by` hashes in each file are those of the frozen code, not of the
current tree; `tests/test_repo_hygiene.py` reads only the files one folder up, so it does
not compare them with the code.

The files one folder up are the same splits scored with the current rules. Those rules were
developed after the first scoring's aggregate numbers were known, so on `test` and `fresh`
they are development results.

The strongest baseline, BM25 plus every tool the vocabulary file names outright, is built from
the router's own text search and vocabulary, so it is not the same here as in the files one
folder up: here it was built with the code and the vocabulary of the first scoring and holds
fewer generic tools and smaller packs (each file gives the count under `generic_tools`). The
benchmark page shows the two side by side.
