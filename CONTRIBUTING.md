# Contributing and development notes

UnrealCLI is open source under the [MIT License](LICENSE): anyone is welcome to read, use,
modify, or fork the code. **However, this repository does not accept external pull requests,
issues, or contributions; external pull requests are closed automatically.**

The notes below document local setup, CI checks, repository layout, rules, and benchmarking
for anyone reproducing results or maintaining a fork. Report security problems privately, as
[SECURITY.md](SECURITY.md) explains.

## Setup

The core is plain Python with no dependencies. From a checkout:

```
python -m unittest discover -s tests -t .
```

That is the whole test suite; it needs no Unreal Engine install. Python 3.11 is the
version inside Unreal Engine 5.9, so code has to run there as well as on a current
Python. Use only the standard library in `ucli/`; `vectors.py` imports its optional packages
inside the functions that need them. The tests of the vector index skip themselves without
them: `pip install -e ".[vectors]"` runs those too, and `ucli vectors build` fetches the model
that two of them need.

To use the `ucli` command from a checkout, `pip install -e .` once, or run
`python -m ucli` with `PYTHONPATH=plugin/UnrealCLI/Content/Python`. `ucli demo` runs the
whole pipeline on the invented catalog in `ucli/data/demo_snapshot.json`, the same one the
unit tests use. A regular install (`pip install .`, pipx, uv tool) carries the rest of the
plugin as `ucli/_plugin` and puts it back together in a per-user cache folder
(`ucli/paths.py`), so `ucli index --project` and `ucli sandbox` work from it too; the list
of plugin files it carries is in `pyproject.toml`, and a test checks it.

## What CI checks

Every push to `main` (and manual `workflow_dispatch`) runs `.github/workflows/ci.yml`:

- the unit tests and doctests on Ubuntu and Windows, with Python 3.11, 3.12, 3.13 and 3.14;
- `ruff check .`, with the settings in `pyproject.toml`;
- the vector search tests with the `vectors` extra installed, and an index built and searched
  with the real model on the invented catalog;
- a wheel build, then, from the installed copy: `ucli --version`, a smoke test without an
  engine that builds a graph from the invented catalog and routes one request through it,
  `ucli demo`, a `ucli setup --dry-run` that must write nothing, then a real setup, `ucli
  doctor` finding the hook that setup wrote and `ucli uninstall` leaving the project as it
  was, and a check that `ucli index` and `ucli sandbox` stop with a clear message without
  an engine or without the plugin files.

`tests/test_repo_hygiene.py` checks the repository itself: nothing that looks like engine
output is tracked or staged (graphs, snapshots, catalog cards, Unreal assets), `LICENSE`
names a copyright holder, line endings stay LF, and the hashes that the routing and cost
results record under `meta` (of the code, the vocabulary and the dev eval set) still match
the files they name. The end-to-end pilot results are not checked: they record what they
have under `provenance`, which the test does not read
([evals/README.md](evals/README.md#results-and-provenance) says what each result file
records). A result whose hashes no longer match is reported as a skipped test that names
the files, because regenerating results takes an engine install. Before publishing
numbers, run it with `UCLI_STRICT_RESULTS=1`, which turns that skip into a failure.

## Environment variables

| Variable | Used by | Meaning |
|---|---|---|
| `UCLI_DB` | every command that reads a graph, and `ucli index` | The graph file when `--db` is not given. Default: `<Project>/Saved/UnrealCLI/graph.db` of the project around the current folder, else `./.ucli/graph.db`. |
| `UCLI_MCP_URL` | `ucli index --mcp`, `ucli mcp`, `ucli call`, `ucli py`, `ucli doctor`, `ucli bench capture`, `ucli bench verify-graph` | The editor's MCP address when no URL is given. It wins over discovering a running editor. Only addresses on this machine are accepted; `ucli index --mcp`, `ucli mcp`, `ucli call` and `ucli py` take `--allow-remote` to lift that for one run. |
| `UCLI_ENGINE` | `ucli index --project`, `ucli sandbox`, `ucli doctor`, `ucli bench pilot` | The engine root when `--engine` is not given. |
| `UCLI_HOOK` | `ucli hook` | `off` (or `0`, `false`) silences the prompt hook. |
| `UCLI_HOOK_LOG` | `ucli hook` | A file to append one line per prompt to: what the hook sent or why it stayed silent, never the prompt. |
| `UCLI_GUARD` | `ucli guard` | `off` turns the `call_tool` guard off. |
| `UCLI_CACHE_DIR` | a regular install | Where the plugin files are put back together. Default: `%LOCALAPPDATA%\UnrealCLI`, `~/Library/Caches/UnrealCLI` or `$XDG_CACHE_HOME/unrealcli`. |
| `UCLI_VECTOR_MODEL` | `ucli vectors`, `ucli route --vectors`, `ucli bench vectors` | A folder that holds the embedding model (`model.onnx` and `tokenizer.json`). Default: `models/all-MiniLM-L6-v2` in the cache folder, where `ucli vectors build` puts it. |
| `UCLI_DEBUG` | every command | `1` shows full tracebacks instead of one-line errors. |
| `UCLI_PILOT_ROOT` | `ucli bench pilot` | The pilot's working folder when `--root` is not given. Default: `ucli_pilot` in the temp folder. A short path with no space; keep it outside the checkout, since it holds engine text. |
| `UCLI_LEARNED_URL` | `ucli bench routing` | Experimental: learned-router endpoints to score when `--learned-url` is not given, comma-separated, each `URL` or `LABEL=URL`. |
| `UCLI_STRICT_RESULTS` | `tests/test_repo_hygiene.py` | `1` makes a stale hash in a routing or cost result fail the test instead of skipping it. |

## Layout

```
plugin/UnrealCLI/                   the Unreal Engine 5.9 plugin (content only)
  Content/Python/ucli/              the core package (standard library only, no `import unreal`)
    decision.py                     intent, entities, subjects, operations, Decision.lookup, route
    graph/                          the SQLite knowledge graph: build.py, store.py, query.py
    router.py                       ranking, task kits, the resolver hook for live names
    pack.py, signature.py           the context pack and its compact signatures
    answers.py                      questions answered from the index
    hook.py, guard.py               the Claude Code prompt hook and call_tool guard
    gateway.py, mcp/                the MCP gateway (stdio server in mcp/stdio.py) and MCP client
    setup.py, doctor.py, demo.py    ucli setup and uninstall, ucli doctor, ucli demo
    cli.py, extras_cli.py           the ucli command
    vectors.py                      optional vector search: embedder, sqlite-vec index, blend, VectorRouter
    learned.py                      experimental, unmeasured client for a locally served router model
    ue/                             finding the engine, headless runs, the sandbox project
    bench/                          routing eval, cost model, pilot, report and figures
    data/                           lexicon.json (the vocabulary), demo_snapshot.json (invented catalog)
  Content/Python/unrealcli.py       the toolset the editor registers (unrealcli.Router)
  Content/Python/unrealcli_editor/  code that imports `unreal`: export, in-editor index, live lookups
  Skills/                           Markdown agent skill shipped with the plugin
tests/                              unit tests, stand-ins for the engine and its MCP server, repository checks
evals/routing/                      the routing eval set (dev, and the held-out test and fresh)
evals/tasks/                        end-to-end tasks for ucli bench pilot (dev, and the held-out test)
evals/results/                      result files; docs/benchmarks.md is generated from them
evals/legacy/                       the old bridge's command registry and the reviewed coverage table
docs/                               architecture, benchmarks and its figures, guides, related work
media/                              scripts that draw the film, the cards and the write-up from result files
.github/                            CI, auto-close workflow and the pull request notice
```

The package lives inside the plugin so the editor and the command line import the same
files. Keep `ucli/` free of `import unreal`; editor-only code goes in `unrealcli_editor/`.

## Rules that are easy to break

**Never commit engine text.** Tool schemas, tool descriptions, server instructions,
skills and template assets come from Epic's licensed engine. Snapshots, graphs (`*.db`),
catalog cards and pilot prompts are generated locally and ignored by git, and the
hygiene test fails if one is tracked. Test fixtures are invented from scratch in
`tests/fixtures.py`; do not build fixtures by editing real schemas. The eval sets, the
end-to-end tasks and the docs may name engine tools by identifier, and template assets by
name and content path, next to original text, and nothing more. The only engine strings
in the code are the two short markers `NOTICE` names, which the code needs to recognize
engine output.

**Leave the held-out splits unread while tuning.** `evals/routing/test.jsonl` and `fresh.jsonl` are
for final numbers. Do not open them, print their requests or tune on them; tune the
vocabulary, weights and rules on `dev.jsonl` only. `ucli bench routing` lists misses for
the dev split only and prints aggregates for the others. The same holds for the end-to-end
tasks: debug and tune on `evals/tasks/dev/`, and do not open `evals/tasks/test/`; validate it
with `ucli bench pilot validate --counts-only`. `evals/README.md` explains what publishing the
held-out sets means for future claims.

**Do not hand-tune to the eval.** A vocabulary entry should be something an Unreal user
would agree with on sight ("HUD" means UI), not a patch for one failing request.

**A new routing rule needs a baseline and a test.** Name the baseline it has to beat
(the baselines and ablations are in `ucli/bench/routing.py`), show the dev result, and
add a unit test on the fixture catalog that shows the behavior without the real engine.

**A change to the rules or the vocabulary means regenerating every result file.** Each
routing and cost result records hashes of the code and the vocabulary that produced it,
and the held-out pilot result those of the code it ran. Regenerating them needs a UE 5.9
install, and the pilot costs API usage.

**No number by hand.** Numbers in the README and the docs come from
`ucli bench report --out docs/benchmarks.md --readme README.md --figures docs/figures --name-held-out-tasks`,
which reads `evals/results`. Regenerate and quote; never type a number in. A test runs the same
command and fails when the page, the README's generated blocks or a figure is out of date.

**State what was measured.** Characters are exact. Tokens are estimated unless the API
counted them (`count_tokens`, or the usage a real run reported). Dollar figures are
modeled unless they came from a real run. Say which, every time.

## Changing retrieval

1. Run `ucli bench routing --eval evals/routing/dev.jsonl --split dev --failures 20`.
2. Make the change. Add or update a unit test on the fixture catalog that shows the
   behavior without the real engine.
3. Run the dev benchmark again and look at the ablation table and the baselines, not
   only the top line.
4. Leave the held-out splits alone until the change is finished.

## Measuring against a real editor

```
ucli index --project path/to/Sandbox.uproject --exclude unrealcli. --db .ucli/graph.db   # headless, no window
ucli bench capture --out evals/results/payload_sizes_ue59.json   # needs a running editor
ucli bench routing --eval evals/routing/dev.jsonl
ucli bench cost --eval evals/routing/test.jsonl --capture evals/results/payload_sizes_ue59.json
```

The bench commands read the graph named by `--db` or `UCLI_DB`, else `./.ucli/graph.db`,
which is where the first line puts it. (Without `--db`, `ucli index --project` writes to
the project's own `Saved/UnrealCLI/graph.db`, which is what the hook reads.)

`ucli index --project` refuses to run while an editor has the same project open: the
headless run and the open editor would both write `Saved/`, and putting the per-user
settings file back afterward would overwrite what the open editor saved. Close the
editor, or pass `--force`. When it knows the project (`--project`, or the one around the
current folder), `ucli index --mcp` reads the editor that has that project open and never
another project's; `--mcp <url>` or `UCLI_MCP_URL` names an editor explicitly.

Headless runs use `-AgentMode -nullrhi`, a timeout and the crash reporter off
(`ucli/ue/headless.py` does this). Do not add code that opens a visible editor.

Record the engine version and changelist with any number you publish. The engine's MCP
server and toolsets are experimental and change between builds.

## Running the end-to-end pilot

The pilot runs real agents on editor tasks, so it costs API usage and starts several
headless editors at once. `evals/tasks/README.md` describes a task and its controls; the
commands, in order:

```
ucli bench pilot templates --root C:/ucli_pilot --engine <engine root>     # the template projects every trial copies
ucli bench pilot validate  --root C:/ucli_pilot --tasks evals/tasks/dev   # each check: noop fails, reference passes twice, wrong fails
ucli bench pilot prepare   --root C:/ucli_pilot --name <run> --tasks evals/tasks/dev --arms stock,python,map,route,hook
ucli bench pilot serve     --root C:/ucli_pilot --name <run> --tasks evals/tasks/dev   # then run the agents (see below)
ucli bench pilot stop      # once every agent is done: checks any trial still open, shuts the editors down
ucli bench pilot score     --root C:/ucli_pilot --name <run> --transcripts <folder> --split dev --out evals/results/pilot_dev.json
```

The agents are not started by `ucli`: `prepare` writes `workflow.js`, a script for Claude
Code's Workflow tool that starts one subagent per trial while `serve` runs, and `score` reads
the subagents' transcripts. [Running the agents](evals/README.md#running-the-agents) in
`evals/README.md` says what each file holds, which model and effort the published runs used,
where the transcripts come from, and what another harness would need.

The working folder holds engine text (prompts with the tool definitions, editor logs): keep
it outside the checkout. For the held-out tasks, use `--counts-only` with `validate` and
`--split test` with `score`, and do not read the run's prompts.

The `route0` setup runs the route call on an earlier copy of the plugin, from a template
named `plugin0`. `ucli bench pilot templates --earlier-plugin-dir <an older plugin/UnrealCLI>`
builds it next to the other templates: a project whose `.uproject` points at the earlier
plugin and whose `Config/DefaultGame.ini` holds the project instruction of that time. The
earlier copy the held-out run used is not in this repository's history yet.

## History

Versions 0.1.0 and 0.2.0 were a C++ bridge plugin and a Node MCP server for Unreal
Engine 5.7. They left the main branch in 0.3.0; their code is at the tags `v0.1.0` and
`v0.2.0` (`git checkout v0.2.0`). The bridge's command registry and the reviewed table
that `docs/legacy-coverage.md` is generated from are in `evals/legacy/`.

## Style

US English. Comments say why, not what. Prefer a readable rule to a clever one: the
point of the decision engine is that a person can read why it decided something. When
editing files that hold backslashes or regular expressions, use a script file rather than
a shell heredoc, which mangles escapes.
