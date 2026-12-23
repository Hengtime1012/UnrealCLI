# UnrealCLI

A decision engine and knowledge graph in front of Unreal Engine 5.9's own MCP tools. It
picks a short list of candidate editor tools for each request and hands the model a compact
"context pack", so the model can skip discovery calls when the pack holds what the task needs. See
`docs/architecture.md`; what was measured is in `docs/benchmarks.md`.

## Layout

- `plugin/UnrealCLI/Content/Python/ucli/` : the core package (standard library only)
  - `decision.py` intent, entities (assets, actors by label, classes in words), subjects, operations, `Decision.lookup`, route
  - `graph/` SQLite knowledge graph: `store.py`, `build.py`, `query.py`
  - `router.py` ranking and task kits; `pack.py` and `signature.py` the context pack
  - `answers.py` lookups answered from the graph
  - `vectors.py` optional vector search (`ucli vectors`, `ucli route --vectors`; needs the `vectors` extra); `docs/vector-search.md`
  - `hook.py` Claude Code prompt hook; `guard.py` the `call_tool` guard
  - `gateway.py` the MCP gateway (`ucli mcp`); `mcp/stdio.py` its stdio server; `mcp/client.py` the MCP client
  - `setup.py` `ucli setup` and `uninstall`; `doctor.py` `ucli doctor`; `demo.py` `ucli demo`
  - `cli.py` and `extras_cli.py` the `ucli` command
  - `learned.py` experimental, unmeasured client for a locally served router model (`ucli bench routing --learned-url` only)
  - `bench/` routing eval, cost model, end-to-end pilot (`pilot*.py`), report and figures; `ue/` headless editor runs
  - `data/lexicon.json` the hand-written Unreal vocabulary (read at query time: edits need no re-index); `data/demo_snapshot.json` the invented catalog the demo and the tests share
- `plugin/UnrealCLI/Content/Python/unrealcli.py` : the toolset the editor registers
- `plugin/UnrealCLI/Content/Python/unrealcli_editor/` : code that imports `unreal` (`live.py` answers from the live editor)
- `tests/` : unit tests on an invented catalog (`tests/fixtures.py`, `tests/stub_unreal.py`, `tests/fake_mcp.py`)
- `evals/routing/` : `dev.jsonl` (tune on this), `test.jsonl` and `fresh.jsonl` (never read)
- `evals/tasks/` : end-to-end tasks for `ucli bench pilot`; `dev/` (tune on this), `test/` (never read)
- `evals/results/` : result files; `docs/benchmarks.md` and `docs/figures/` are generated from them
- `evals/legacy/` : the UE 5.7 bridge's command registry and reviewed coverage table; the bridge itself is at the git tag `v0.2.0`

## Commands

```
python -m unittest discover -s tests -t .           # all tests, no engine needed
ucli demo                                            # the whole pipeline on the invented catalog, no engine
ucli index --project <Game.uproject> --db .ucli/graph.db   # build the graph (headless editor); bench reads --db, UCLI_DB or ./.ucli/graph.db
ucli doctor --project <Game.uproject>                # check the plugin, engine, graph, hook and editor; changes nothing
ucli route --explain "set the roughness on MI_Rock to 0.4"   # see a decision and its pack
ucli bench routing --eval evals/routing/dev.jsonl    # retrieval quality with baselines and ablations
ucli bench vectors --eval evals/routing/dev.jsonl    # vector search against BM25; no engine needed (names-only catalog)
ucli bench pilot validate --root <pilot root> --tasks evals/tasks/dev   # prove each end-to-end task's check
ucli bench pilot sessions --root <pilot root> --name <run> --tasks evals/tasks/dev --size 3   # plan long sessions: several tasks per agent, one after another
ucli bench report --out docs/benchmarks.md --readme README.md --figures docs/figures --name-held-out-tasks   # regenerate the page, the README's numbers and the figures from evals/results
```

Without an install, run `python -m ucli` with `PYTHONPATH=plugin/UnrealCLI/Content/Python`.

## Rules

- `ucli/` must run on Python 3.11 with no third-party imports and no `import unreal`.
  `vectors.py` is the exception: it imports the `vectors` extra inside the functions that need it.
- Never commit engine text: snapshots, `*.db`, catalog cards, tool descriptions, template
  assets. Fixtures are invented; the eval and docs name tools by identifier only.
- Do not open `evals/routing/test.jsonl` or `fresh.jsonl`, and do not print their requests.
  Tune on dev. A change to the rules or vocabulary means re-running every result file.
- Do not open `evals/tasks/test/` while tuning, and do not print its tasks: debug and tune on
  `evals/tasks/dev/`, and validate the held-out tasks with `--counts-only`.
- No number goes into README or docs by hand: regenerate `docs/benchmarks.md` and quote
  from it. Characters are exact, tokens are estimates unless counted by the API, costs are
  modeled unless a real run produced them.
- A new routing rule needs the baseline it has to beat (see `bench/routing.py`) and a test.
- Headless editor runs use `-AgentMode -nullrhi`, a timeout, and the crash reporter off
  (`ucli/ue/headless.py` does this). Do not open a visible editor.
- When editing files with backslashes or regular expressions from a shell, write a script
  file instead of a heredoc: escapes get mangled.
