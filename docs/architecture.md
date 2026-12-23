# Architecture

UnrealCLI sits in front of the tools Unreal Engine 5.9 already exposes to AI agents. It adds
no editor operations of its own. For each request it picks a short list of candidate engine
tools, resolves the names the request uses, and hands the model those tools as a short block
of text: the context pack.

```
request ──▶ decision engine ──▶ knowledge graph ──▶ router ──▶ context pack ──▶ model ──▶ call_tool ──▶ Unreal
            what is asked       where it lives      which tools   what to send            (Epic's MCP server)
```

Everything left of "model" runs locally and calls no model. How long it takes is measured on
the benchmark page ([hook latency](benchmarks.md#hook-latency)). File names below are relative
to `plugin/UnrealCLI/Content/Python/`.

## Why it exists

A stock UE 5.9 editor exposes far more tool definitions than a model can be handed up front
([what the catalog costs](benchmarks.md#what-the-catalog-costs) has the measured sizes). Epic's
answer is tool search: the MCP server registers four meta-tools (`list_toolsets`,
`describe_toolsets`, `describe_tools`, `call_tool`), and the model discovers the rest on demand.
That works, and it costs a discovery conversation per task:

| Step | What comes back |
|---|---|
| `list_toolsets` | every toolset with its description |
| `describe_toolsets` | one toolset's tools with their descriptions |
| `describe_tools` | one tool's full JSON Schema |

The benchmark page gives the size of each reply. They stay in the conversation and are read
again on every later turn. UnrealCLI does the same lookup outside the model, and adds what the
engine's catalog cannot know: which asset, actor or class the request means, and what a task
of that shape usually needs.

## 1. Decision engine

`ucli/decision.py`, with the vocabulary in `ucli/data/lexicon.json` (read by `ucli/lexicon.py`).

Rule based, deterministic and readable. For a request it produces a `Decision`:

- an **intent**: `lookup` (answerable from project data), `inspect`, `mutate`, `build`,
  `debug`, `code` or `conceptual` (no tool needed);
- **domains** and a **verb** class, from the vocabulary;
- **entities**, resolved against the graph: content paths, asset names (exact, by naming
  prefix, or loosely from descriptive words), folders the index lists assets under, class
  names, placed actors by their outliner label (from a live resolver inside the editor, or
  from the actor records of the index), and actor or component classes written in words
  ("point light", "sphere collision component"), which resolve to the class and its
  `/Script/` path;
- **subjects**: what the request acts on (an actor, a component, the level, an asset, a
  Blueprint, a class);
- **operations**: steps whose tools are known whatever the topic. Some are situations with a
  known first step ("the mesh I have open" needs the tool that says what is open; "every
  static mesh in the project" needs the asset search). Others are steps a task of a given
  shape needs: placing an actor, the generic property tools when no specialized setter
  covers a change, an actor's components, saving a changed asset, compiling an edited
  Blueprint. Each operation in `lexicon.json` has patterns, conditions (`when`: intent,
  access, verbs, subjects, names the index does not know, whether a specialized tool leads),
  the tools it calls for with alternatives, whether it goes first or last, and a note per
  tool. These task kits are data: changing one needs no code;
- a **lookup** (`Decision.lookup`) for a question about what uses what: the relation
  (referencers or dependencies), the subject (the thing used, not the level it is asked
  about), the kind of asset the answer keeps to, the depth (one hop, or several for
  "indirectly", "through others" or "safe to delete"), whether it asks how many, and the
  level it is scoped to;
- a **route**: answer from the graph, build a pack, build a wider pack with the discovery
  tools kept in play, or pass through with no tools;
- a model **tier**, a tool count and a token budget, and the **reasons** behind all of it
  (`ucli route --explain`).

It is built to stay out of the way when it has nothing to add. General questions about how
Unreal works should get nothing. Text that is mostly not English gets nothing, and neither
does a request that a function-word test reads as Spanish, French, German, Portuguese or
Italian: the vocabulary and the rules are English. Negated clauses ("don't delete ...") are
not read as requests. A prompt that nothing ties to the editor (no asset, no content path, no
situation in the editor, no Unreal word) is left alone by the prompt hook. These rules are
not complete; the benchmark page says how often a request that needs no tool still got a pack.

The model tier is experimental and unvalidated. `ucli route --explain` prints it, nothing
acts on it, and nothing in this repository claims a saving from it.

## 2. Knowledge graph

`ucli/graph/build.py`, `ucli/graph/store.py`, `ucli/graph/query.py`: one SQLite file per
project, built from a snapshot of what the engine reports about itself (`ucli/snapshot.py`).
The snapshot comes from one of three places:

- a headless editor run (`ucli index --project`; `ucli/ue/headless.py` starts the editor with
  `-AgentMode -nullrhi`, a timeout and the crash reporter off, and
  `unrealcli_editor/export.py` writes the snapshot);
- a running editor's MCP server (`ucli index --mcp`): the tool catalog only, no assets;
- inside the editor, the live Toolset Registry (`unrealcli_editor/state.py`), cached as
  `editor_graph.db` with no asset references (see below).

| Node | From |
|---|---|
| `toolset`, `tool` | the Toolset Registry's schemas |
| `class` | class titles in tool parameters; the reflected class hierarchy; native Actor and ActorComponent classes with their `/Script/` paths |
| `type` | titled structs and enumerations in tool schemas |
| `asset` | the Asset Registry |
| `actor` | placed actors saved one file per actor; the actors of the level open at export, with their label, class and object path |
| `domain` | the vocabulary file |
| `skill` | the registry's agent skills |

| Edge | Meaning | Derived from |
|---|---|---|
| `has_tool` | toolset → tool | catalog |
| `takes`, `takes_class` | tool → class or type it has a parameter of | parameter schemas |
| `returns` | tool → class or type it produces | output schemas |
| `mentions` | tool → tool its description names | descriptions |
| `is_a` | class → superclass; asset or actor → class | reflection; Asset Registry |
| `child_of` | Blueprint → parent class or parent Blueprint | Asset Registry tags |
| `depends_on` | asset → asset | Asset Registry |
| `in_level` | placed actor → level | one-file-per-actor paths; the export |
| `in_domain` | toolset or class → domain | vocabulary |

Only `in_domain` is hand-written, and the router reads the vocabulary file itself at query
time, so an edit takes effect on the next request with no re-index. Nothing is extracted by a
model, so building the graph spends no tokens. The native classes and the level's actors are
optional parts of a snapshot; a graph built without them is read the same way.

What the edges buy:

- **Entity grounding.** "Tint MI_Rock" shares no word with the tool that does it. The graph
  resolves `MI_Rock`, walks `is_a` to its class and superclasses, follows `takes` backwards to
  the tools that accept one, and from those to their toolsets. Hub classes that a large share
  of the catalog accepts (`Actor`, `Object`) are down-weighted the way IDF down-weights common
  words.
- **Making something new.** "Make a new level sequence" names a kind of asset, not an asset.
  The graph maps the kind to its class and follows `returns` backwards to the tool that
  produces one. "Add a point light" resolves the words to the native class, whose path a
  spawn tool takes.
- **Addresses.** An actor the request names by its label is printed with its object path,
  class, a few components and the assets it uses, so the model does not have to search the
  level for it.
- **Companions.** A tool that needs a pin id or a node reference is useless without the tool
  that returns one. `returns` edges find the producer.
- **Read before write.** A change usually needs a name or an index first (a body, an emitter,
  a parameter). The reader is found by shape, not from a list: a read-only tool in the same
  toolset that needs nothing but the asset and whose name says summary, structure or list.
- **Reference questions.** "What would break if I delete this texture?" is a walk of
  `depends_on`, several hops, done locally in one step. A level and its placed actors depend
  on each other, so the walk does not go through a level to that level's other actors, and
  placed actors are reported as a count per level.
- **Stale references.** The Asset Registry keeps a dependency after its target is deleted or
  moved. The exporter lists every asset under the project's content roots, so a dependency on
  an unlisted package under one of them points at nothing. The graph marks such a target as
  stale: its name is not resolved to a path a tool could be called with, a dependency answer
  reports it apart, and a question about it says who still references it. Epic's
  `GetDependencies` leaves these out. `ucli bench verify-graph` compares the graph's reference
  edges with the live editor's ([export integrity](benchmarks.md#export-integrity-the-graph-against-the-live-editor));
  it checks the export, not whether a snapshot is still current.

## 3. Router

`ucli/router.py`.

```
score(tool) = (floor + text) × (1 + context) × verb factor
```

`text` is BM25 over the tool's name (split on case), description and parameter names. It is
field-aware: a word that a tool's text shows only inside an example (a quoted value, an
"e.g." list, a "for example" clause) counts for a fraction of a word in its name or
description (`EXAMPLE_WEIGHT`), unless the request also names a word of the tool's own name.
Numbers and single letters in a request are values to pass, not words to search for.
`context` says how well the tool's toolset fits: a toolset-level BM25 prior, the domains the
request named, and whether the toolset works on the class of a named asset or actor. Context
multiplies text, so a tool still has to match what was asked. The verb factor prefers tools
that change things for a change and readers for a question, and ranks down a tool named for
one particular kind of change (rename, remove, replace) unless the request asks for it
(`specific_tool_verbs` in the vocabulary).

The pack is then assembled in the order a model would use it: the first steps the operations
call for, the best matches with the reader of what the first one changes, the closing steps
(saving, compiling, the generic property tools when no specialized setter leads), the weaker
matches, and companions. First steps, the best match and closing steps are marked essential:
the token budget sheds their detail but never drops them. When the ranking is confident about
a single change, only the tools within reach of the best one stay. When it is unsure, the
pack widens and the generic fallbacks are added.

It says nothing rather than guess. A request with no recognized topic, no named thing and no
operation is matched on stray words alone; unless that match is strong, the router abstains.
When the best tools share no word with the request, the result is marked a guess, and a
caller that did not ask (the prompt hook) gets nothing.

Inside the editor, `Router.route(..., resolver=...)` asks a resolver once about the names the
index could not resolve, and a name the resolver knows becomes a placed actor with its object
path (see [live answers](#5-answers)). Every signal can be switched off in `RouterConfig`, and
the benchmark reports what each contributes. One idea did not survive that: ranking each
clause of a multi-step request separately and interleaving the results put no more of the
needed tools into packs on the dev split, so it ships switched off (`use_clauses`) and is
reported as a variant.

## 4. Context pack

`ucli/pack.py`, `ucli/signature.py`.

A pack is a short text block: candidate tools grouped by toolset, the assets, actors and
classes the request named with their paths, and notes. Tool schemas are printed as compact
signatures:

```
SetScalarParameter(instance: ref<MaterialInstanceConstant>, name: string, value: number)  [write]
```

instead of a JSON Schema each. The notation is checked, not trusted: the test suite parses
every printed signature back and requires the result to match the original schema's call
shape (names, nesting, types, required flags, enumerations, constraints, scalar defaults,
reference classes), and the benchmark does the same for the whole real catalog
([what the catalog costs](benchmarks.md#what-the-catalog-costs)). Schema keywords the notation
does not model are printed as exact JSON.

The rules that shape it:

- **Candidates, not orders.** The pack says how to call the tools and ends with the way out,
  cheapest first: a keyword search (`find_tools` inside the editor and in the gateway,
  `ucli route "<keywords>"` in the hook), then `describe_tools` for one tool's schema, then
  `list_toolsets`, with the size of its reply estimated from the index. The one example call
  is shown only when the best tool scores clearly above the next (`LEAD_RATIO`), never for a
  tool that deletes or executes, never for a change when the request only reads, and never
  filled in with the asset a request copies or renames. Tools that remove something are
  tagged `[write, deletes]`, and a request that removes or overwrites something gets a
  one-line caution.
- **Data, not instructions.** Tool descriptions come from the engine and from any plugin that
  registers toolsets, and asset names come from the project. They are labeled as catalog or
  project data, and names are printed only when they look like identifiers. The classifier's
  guesses (intent, domains) stay out of the text the model reads.
- **A budget.** An enumeration longer than `MAX_ENUM_VALUES` is cut to its first few values,
  plus the ones the request names, and a count. Detail is shed from the least relevant tools
  first; then whole tools go, the one that costs the most characters for its rank first,
  counting the type definitions only it needs. A character cap, which the prompt hook sets,
  is a wall: a pack that cannot fit under it is not sent.
- **Addresses, not searches.** Actors named in the request are printed with their object
  path, class, components and the assets they use; classes named in words with their class
  path. For the small toolsets of the best candidates, one line names their other tools, so a
  step the pack missed costs one `describe_tools` call.
- **One call for several steps.** When the pack offers several steps and the catalog has the
  engine's `execute_python` tool, one line says the steps can run in one script, each as
  `await call_tool(...)`.

`keyword_search` (the `find_tools` tool) is the same pack built from plain retrieval: none of
the routing rules apply, nothing abstains, and at most the number of tools asked for comes
back.

## 5. Answers

`ucli/answers.py` answers questions about the project from the index, with no model call:
what uses an asset, what it depends on, several hops at once, how many, which assets are
unused, what is in a folder. An answer keeps to the kind of asset, the folder, the depth and
the level the question names, declines when it cannot be right (an index without asset
references, a kind it cannot tell, a subject the index lacks), and never answers about a name
several assets share as if it were one. Each answer says it comes from the index and when the
index was built, and the pack that carries it adds the live call that answers the same
question, ready to send.

Inside the editor, `unrealcli_editor/live.py` asks the live editor instead:

- `resolve_names`: which actor of the open level a name is, by its outliner label, in one
  pass over the level's actors, with its object path, components and the assets it uses;
- `answer_reference_question`: relationship questions (`Decision.lookup`) answered in one
  reply from the live Asset Registry, limited to the class asked about, following indirect
  chains, with the count first when asked, and placed actors that use an asset counted in the
  open level;
- `confirm_assets`: the assets a reply is about to print, checked against the live registry,
  so an asset moved since the index was built is printed at its current path.

Every live reply names its source and labels the names in it as project data.

## Where it runs

One standard-library-only Python package, several hosts. Which index each one reads matters:

| Host | Entry | Index | Live parts |
|---|---|---|---|
| **Inside the editor** | `unrealcli.py` registers `unrealcli.Router` in Epic's Toolset Registry, for any client of the editor's MCP server | `<Project>/Saved/UnrealCLI/editor_graph.db`, built from the live registry on first use; asset names and classes, native classes, no references | actor names, relationship questions, printed asset paths |
| **Prompt hook** | `ucli hook` (`ucli/hook.py`), a Claude Code `UserPromptSubmit` hook | `<Project>/Saved/UnrealCLI/graph.db` from `ucli index`; when that is missing and neither `--db` nor `UCLI_DB` names one, the editor's index beside it | none: a snapshot, and answers say when it was built |
| **Gateway** | `ucli mcp` (`ucli/gateway.py`, served over stdio by `ucli/mcp/stdio.py`), for any MCP client | `graph.db`, opened per call | none; the engine's four meta-tools are forwarded to the editor through `ucli/mcp/client.py` |
| **Command line** | `ucli` (`ucli/cli.py`, `ucli/extras_cli.py`) | `graph.db`, or `--db` | `ucli call` and `ucli py` forward one call to a running editor |

The in-editor index is rebuilt when the tool catalog, the graph schema, the build code, the
`ucli` version or the vocabulary changes, but not when assets change; `refresh` rebuilds it.
It holds no asset references because asking the registry for every asset's dependencies is
what takes time on a large project, so reference questions there are always asked live.

Around these sit the pieces that connect and check them. `ucli setup` (`ucli/setup.py`)
writes the gateway into each client's MCP configuration, the prompt hook into Claude Code's
project settings, the plugin into the `.uproject` and the route instruction into
`Config/DefaultGame.ini`, shows every change as a diff first, and records what it wrote so
`ucli uninstall` can undo exactly that. `ucli doctor` (`ucli/doctor.py`) checks Python, the
plugin files, the project, the engine version, the index, the hook entry, a running editor
and the route instruction, and changes nothing. `ucli guard` (`ucli/guard.py`) is an opt-in
Claude Code `PreToolUse` hook that asks before an editor tool that changes something runs
through `call_tool`. A regular install carries the plugin files inside the package and puts
them together in a per-user cache folder (`ucli/paths.py`), so indexing works without a
checkout.

## How it is measured

`ucli/bench/` holds the instruments; `docs/benchmarks.md` is generated from their result files
by `ucli bench report` (`bench/report.py`, figures by `bench/charts.py`), and no number on it
is typed by hand.

- **End to end** (`bench/pilot.py`, `pilot_run.py`, `pilot_score.py`, `pilot_report.py`).
  Real agents do editor tasks under several setups: the engine's tool search alone, the
  engine's Python path, the pinned name map, the plugin's route call, the prompt hook's pack,
  the gateway, and the route call as it was before the fixes the dev tasks led to (the
  plugin's earlier code with the project instruction of that time, which did not mention
  `find_tools` or steer away from `list_toolsets`). Each trial gets a fresh headless editor
  (a lane) with its own copy of a template project. A local lane server forwards and logs
  every tool call and, when the agent says it is done, runs the task's check inside the
  editor; the agent is not told the verdict. `ucli bench pilot validate` proves each check
  first: doing nothing must fail, the reference solution must pass on two fresh editors, a
  plausible wrong solution must fail. Scoring joins the lane server's log with the token
  counts the API reported in the agents' transcripts. Tasks are in `evals/tasks/` (see its
  README).
- **Retrieval** (`bench/routing.py`, `bench/evalset.py`): each request's pack scored against
  labels, next to baselines (text search alone, generic tools alone, the two together) and
  ablations.
- **Catalog and cost** (`bench/capture.py`, `bench/costmodel.py`): the sizes of the engine's
  discovery replies, measured from a running editor, and a modeled cost of discovery under
  stated assumptions.
- **Export integrity** (`bench/verify.py`): the graph's reference edges against the live
  Asset Registry.

The routing and cost results record hashes of the code, the vocabulary and the eval set
that produced them, and `tests/test_repo_hygiene.py` reports one whose code has changed
since. The end-to-end results record less (no hash of the task set, and for the dev runs
no hash of the code that ran them), and the test does not check them;
[evals/README.md](../evals/README.md#results-and-provenance) says what each result file
records.

## What it deliberately is not

- Not a replacement for Epic's tool search. The four meta-tools stay registered and stay the
  way out when a pack does not fit.
- Not a source of truth about the project. Outside the editor the index is a snapshot; inside
  it, ranking still uses a cached index. The editor is the authority.
- Not a learned router. Routing is rules, text search and the graph. `ucli/learned.py` is an
  experimental client for an optional locally served router model, reached only through
  `ucli bench routing --learned-url`; it is unmeasured and no result from it is published.
- Not a vector database with a router on top. Embeddings are an optional second text match
  ([vector-search.md](vector-search.md)); the default path uses none.
- Not a second way to drive the editor. `ucli call` and `ucli py` forward one call to the
  engine's own tools; every change goes through Epic's toolsets.
