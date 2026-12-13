## What this changes

<!-- What changes and why, in a few sentences. Link the issue if there is one. -->

## How it was tested

<!-- The commands you ran and what they showed. For a routing change, the dev-split
     result before and after, from `ucli bench routing --eval evals/routing/dev.jsonl --split dev`. -->

## Checklist

- [ ] `python -m unittest discover -s tests -t .` passes, and new behavior has a test on the invented catalog in `tests/fixtures.py`.
- [ ] `ucli/` still runs on Python 3.11 with the standard library only, and has no `import unreal`.
- [ ] **No engine text.** Nothing here comes from Epic's engine: no snapshots, `*.db` graphs, catalog cards, tool descriptions, schemas or template assets. Fixtures are invented; eval data and docs name engine tools by identifier only.
- [ ] **Held-out data untouched.** I did not open, print, edit or tune on `evals/routing/test.jsonl` or `evals/routing/fresh.jsonl`, nor any other split `evals/README.md` calls held out.
- [ ] **Numbers only from generated files.** Any number added to the README or docs was regenerated with `ucli bench report` from `evals/results`, not typed by hand, and says whether it is exact, estimated or modeled.
- [ ] **A new routing rule has a baseline and a test.** A change to the decision engine, ranking or vocabulary names the baseline it has to beat (see `ucli/bench/routing.py`), shows its dev-split result, and adds a unit test. Because it changes rules or vocabulary, every result file needs regenerating: done, or noted here if you have no engine to do it with.
- [ ] User-visible changes have a line under "Unreleased" in `CHANGELOG.md`.
- [ ] Text is in US English.
