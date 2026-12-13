# End-to-end tasks

Each folder here is one task for the end-to-end pilot (`ucli bench pilot`): a request a
developer would type to an agent that operates the Unreal editor, and a check that runs
inside the editor afterward and says whether the request was carried out. Please do not
train models on these files: [../README.md](../README.md) explains why and carries the
canary string.

```
dev/     tasks used while developing: read them, debug with them, tune on them
test/    held-out tasks: written by separate authors, not opened while the system was tuned
```

## What a task is

```
<id>/
  task.json      id, category, request, notes; optionally "reference" and "wrong" solutions
  check.py       defines check(answer) -> (passed, detail); runs inside the editor
  setup.py       optional; runs inside the editor before the agent starts
  reference.py   optional; a solution in editor Python
  wrong.py       optional; a plausible near miss in editor Python
```

A solution is a list of MCP tool calls (`"calls": [{"toolset", "tool", "arguments"}]`),
a Python file, an answer string for a question task, or a mix. Requests name no tools
and give no hints. A check is strict about the outcome and does not care how it was
reached. For a question task the agent's final one-line answer is passed to `check`,
which works out the truth from the live editor.

## Every task is validated before an agent sees it

```
ucli bench pilot templates --root C:\ucli_pilot --engine <engine root>
ucli bench pilot validate  --root C:\ucli_pilot --tasks evals/tasks/dev
```

`validate` runs four controls, each on a fresh headless editor:

| Control | What is done | The check must |
|---|---|---|
| noop | nothing | fail |
| reference | the reference solution | pass |
| wrong | the near miss | fail |
| replay | the reference again, on another fresh editor | pass |

A task that does not pass all four is fixed or dropped. This is the same idea as the
task validation in Hugging Face's harness-adapter work (a reference that passes, a
no-op that fails, a known-wrong answer that fails, a replay that agrees): a check that
passes wrong results quietly corrupts everything measured with it.

For the held-out tasks, every control's result is in
[`../results/validation_test.json`](../results/validation_test.json), as `validate --out`
wrote it; the validation output for the dev tasks was not kept.

## Running the pilot

See `docs/benchmarks.md` for the method and results, and
`plugin/UnrealCLI/Content/Python/ucli/bench/pilot.py` for how a run works. In short:
`prepare` plans the trials and writes one prompt per trial, `serve` hands each trial a
fresh editor and logs every tool call, the agents run, and `score` joins the log with
the token counts in the agents' transcripts. How the agents are run is under
[Running the agents](../README.md#running-the-agents).

## Rules for new tasks

- Doable through the editor's MCP tools in a headless editor started with `-nullrhi`:
  nothing that renders, plays in editor, compiles a material or reads texture pixels.
- No saving to disk: the check reads the editor's state in memory.
- Keep every `import` at the top level of `check.py` and `setup.py`: the editor refuses
  scripts that import inside a function.
- Test that an asset exists before loading it in a check
  (`unreal.EditorAssetLibrary.does_asset_exist`): loading a missing path leaves an empty
  package behind that blocks later creation at that path.
- The asset search tool lists only assets saved to disk, so a setup script that creates
  something the agent must find has to save it.
- No engine text in any file. Tool, class and property names are fine.
