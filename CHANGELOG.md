# Changelog

All notable changes to this project are documented in this file.

The format is based on [Keep a Changelog](https://keepachangelog.com/en/1.1.0/), and the
project uses [Semantic Versioning](https://semver.org/spec/v2.0.0.html). Before 1.0,
anything may change between minor versions.

## [Unreleased]

### Added

- Optional vector search over the tool catalog, in the `vectors` extra: `ucli vectors build`
  embeds every tool with a small local model into a sqlite-vec index next to the graph, `ucli
  vectors search` ranks tools by vectors, by BM25 or by both blended, and `ucli route --vectors`
  uses the blend inside the full router. Off by default; the core still has no dependencies.
- `ucli bench vectors` compares the text matches on the labeled requests, on a catalog of tool
  names that needs no engine, or on a real graph with `--db`. `docs/vector-search.md` has the
  tables. The result is mixed: vectors did not clearly beat BM25 by themselves; blended with it
  they put the right tool first more often on some splits, but the router's pack held a right
  tool no more often on any, so vector search stays off by default.

## [0.3.0] - 2026-12-13

The project changes direction. Unreal Engine 5.9 ships its own MCP server and toolsets, so
UnrealCLI stops being a second way to drive the editor and becomes a layer in front of the
engine's tools: it reads each request and offers the model a short list of candidate editor
tools, with the assets and actors the request names already resolved. This is a
research prototype; `docs/benchmarks.md` says what was measured and what was not.

What the measurements say, in words (`docs/benchmarks.md`, generated from the result files,
has the numbers): on the held-out end-to-end tasks, agents added less context per task under
each UnrealCLI setup than under Unreal's own tool search, with intervals that exclude zero,
and the route call setup as it was before the fixes (the plugin's earlier code and its
earlier instruction) saved less than the current one on the same tasks. Every trial of that
run was one task in a fresh session, the best case for anything that saves discovery. In
sessions of several tasks, run afterward on the same tasks, the prompt hook and the gateway
still added less context and cost less than Unreal's own tool search, by smaller margins and
on too few sessions for an interval; every request passed under every setup. No setup was
compared with the text-search baseline of the retrieval benchmark. On labeled requests the rules were not tuned on, the router's pack is
smaller than that baseline's, and the data cannot tell the two apart at holding the right
tool.

### Added

The router:

- `ucli`, a Python package that uses only the standard library and runs on the engine's
  Python 3.11: a rule-based decision engine, a SQLite knowledge graph of tools, classes,
  project assets and placed actors, BM25 retrieval with graph grounding, and a context pack
  built to a token budget.
- A vocabulary file (`ucli/data/lexicon.json`) read at query time: domains, verbs, asset
  naming prefixes, the words that tie a prompt to Unreal, and "operations" with conditions
  (intent, access, verbs, subjects, unknown names, whether a specialized tool leads). These
  task kits give a request of a given shape the steps it needs whatever its topic: place an
  actor, set a property through the generic tools, list an actor's components, save,
  compile a Blueprint. The token budget never drops such a step.
- Field-aware text scoring: a word a tool's text shows only in an example or an allowed
  value counts for less than one in its name or description. Numbers and single letters in
  a request are not searched for.
- Names resolved before the model reads them: placed actors by their outliner label (live
  inside the editor, from the index elsewhere), printed with their object path, class,
  components and the assets they use; actor and component classes written in words ("point
  light"), printed with their class path.
- Relationship questions read into `Decision.lookup` (the relation, the thing used, the kind
  of asset, the depth, whether it asks how many, the level) and answered in one reply: live
  inside the editor, from the index elsewhere, with the time the index was built and the live
  call that checks it. Index answers keep to the kind of asset and the folder asked about.
- Compact tool signatures, with a parser that reads every printed signature back and
  compares call shapes. Schema keywords the notation does not model are printed as exact
  JSON, and long enumerations are shortened.
- Pack rules: an example call only when one tool clearly leads, never for a tool that
  deletes or executes and never filled in with the asset a request copies or renames;
  `[write, deletes]` tags and a caution line; the other tools of small toolsets named; one
  line saying several steps can run in one `execute_python` call; a closing line that names
  the cheapest way out, a keyword search first.
- Guards against misreading: a request that reads as Spanish, French, German, Portuguese or
  Italian gets nothing, and request, name and path lengths and repeated words are capped.
- Stale references (a dependency whose target was deleted or moved) are marked in the graph
  and reported apart, by lookups and by the in-editor `where_used` and `depends_on`.

The ways in:

- `plugin/UnrealCLI`, a content-only UE 5.9 plugin that registers the `unrealcli.Router`
  toolset (`route`, `find_tools`, `where_used`, `depends_on`, `refresh`) with the engine's
  Toolset Registry and ships a Markdown agent skill. `find_tools` is plain keyword
  retrieval; `where_used` and `depends_on` follow several hops and take a `kind`; printed
  assets are checked against the live Asset Registry; every tool catches its own errors.
- `ucli hook`, a Claude Code `UserPromptSubmit` hook that adds a pack to prompts that name
  something in the editor and stays silent otherwise. It sends the notation legend once per
  session, falls back to the editor plugin's index, and with `UCLI_HOOK_LOG` logs what it did
  without the prompt.
- `ucli mcp`, a gateway for any MCP client over stdio: `route`, `find_tools`, `where_used` and
  `depends_on` from the project index, next to the editor's four tool-search tools forwarded
  unchanged. Long results are cut and served through `more`. Both the per-request
  (2026-07-28) and the handshake eras of the protocol are served.
- `ucli setup` and `ucli uninstall`: the gateway in the configuration of Claude Code, Codex
  CLI, Cursor, Gemini CLI or Claude Desktop, the prompt hook for Claude Code, and the plugin
  and the route instruction in the project. Every change is shown as a diff first and undone
  exactly from a record of what was written.
- `ucli guard`, an opt-in Claude Code `PreToolUse` hook that asks before an editor tool that
  changes something runs through `call_tool`.
- `ucli demo`: the shipped router and prompt hook on an invented catalog and project
  (`ucli/data/demo_snapshot.json`, which the unit tests share), with no engine, model or
  network.
- `ucli doctor`: checks Python, the plugin files, the project, the engine version, the
  index, the hook entry, a running editor and the route instruction, with one fix per
  problem. It changes nothing.
- `ucli call` and `ucli py`: one editor tool, or a Python snippet, through a running
  editor's MCP server.
- Commands: `ucli index` (a headless editor export, a running editor's MCP server, or a
  snapshot), `ucli route`, `ucli graph`, `ucli map`, `ucli trim`, `ucli cards`,
  `ucli sandbox` and `ucli legacy-coverage`. Errors are one line (`UCLI_DEBUG=1` shows the
  traceback), a mistyped command gets a suggestion, and `ucli index` checks its inputs and
  the engine version before it starts an editor.
- A regular install (`pipx`, `uv tool` or `pip` from the Git URL) carries the plugin files and
  puts them together in a per-user cache folder, so it can index a project without a
  checkout.

The evidence:

- `ucli bench pilot`: an end-to-end harness in which agents do editor tasks in fresh
  headless editors under several setups (the engine's tool search, the engine's Python path,
  a pinned name map, the plugin's route call, the prompt hook's pack, the gateway). A check
  inside the editor grades each task, and scoring uses the token counts the API reported.
  `ucli bench pilot validate` proves each check first: doing nothing fails, the reference
  solution passes twice, a wrong solution fails. Tasks are in `evals/tasks/dev` and
  `evals/tasks/test`.
- `ucli bench pilot sessions` and `score-sessions`: the same harness with several tasks per
  agent session, one after another, to measure what a setup saves once the agent already
  holds what earlier requests made it look up. It reports per session, per request and by
  session length. The first run is `evals/results/pilot_long_test.json`, and
  `docs/benchmarks.md` reports it under "Long sessions" (`evals/README.md`, "Long sessions",
  says how it was run).
- Live Claude Code long-task case study (`evals/tasks/live_long/trial-beacon-stage/` and
  `evals/results/live_long_task_ue59.json`): one 7-subsystem authoring task run live in
  Claude Code against headless UE `5.9.0-61469031` (121 toolsets, 2,359 tools) with a
  16-check reload grader validated at `0/16` (noop) and `16/16` (reference), comparing
  direct HTTP MCP (`stock`), `ucli mcp` (`gateway`), and the default `ucli setup` stack
  (`gateway + prompt hook`), `N = 1` per arm. `docs/benchmarks.md` reports the full table
  and limits under "Live Claude Code long-task case study".
- `ucli bench`: routing quality against baselines and ablations (`routing`), a modeled cost
  of discovery over sessions with prompt caching (`cost`), the catalog's size under each way
  of exposing it (`catalog`), a capture of the engine's discovery payload sizes (`capture`),
  a check of the graph's reference edges against the live Asset Registry (`verify-graph`),
  SVG figures (`charts`), and a generator that writes `docs/benchmarks.md` and the README's
  numbers from result files (`report`). Each routing and cost result records hashes of the
  code, the vocabulary and the eval set that produced it, which `tests/test_repo_hygiene.py`
  checks; the held-out pilot result records code hashes that the test does not read, and the
  dev pilot results, the catalog and the engine captures record none. The hashes read CRLF
  as LF, so a Windows checkout reproduces them.
- `docs/benchmarks.md` leads with the end-to-end runs: means per setup, differences paired
  by task with bootstrap intervals, what reached the agents split by who replied (next to
  what the tools returned in full), how often the gateway cut a result, a line for each
  trial that did not pass, the held-out tasks named one by one with the tokens each added,
  and the retrieval results both as first scored and as scored again after the rules changed
  (`evals/results/first/` holds the first scoring). Its limits say what one task per
  session, the harness's paging and the session's own standing instructions do to the
  numbers, and a section on long sessions shows what a session has added and cost after
  each task, with a figure.
- `media/`: scripts that draw the short film, the link cards and the website write-up from
  the result files, so their numbers cannot drift from the data. They need Pillow and ffmpeg
  and are not part of the package. The published film opens with a rendered clip of one
  task's result; the clip is engine content and is not in the repository, so a film built
  from the repository alone starts at the title card.
- `ucli bench routing --learned-url`: scores an optional locally served router model next to
  the rule-based one. Its client (`ucli/learned.py`) checks every tool name the model
  returns against the catalog before it goes into a pack. Experimental and unmeasured: no
  result from it is published.
- A routing eval set written by persona agents blind to the tool catalog: 150 requests
  for tuning, 150 held out from the same authors (the text of 12 was shown to the tuning
  session by accident; results are reported with and without them), and 80 from new
  authors written after the rules were frozen. `evals/README.md` says what that does and
  does not show, and carries a canary string and a request not to train on the data.
- `docs/legacy-coverage.md`: each of the 323 legacy bridge commands marked covered,
  partial or unique against the UE 5.9 tool catalog.
- Unit tests on an invented catalog (no engine needed), and repository checks in
  `tests/test_repo_hygiene.py`: no engine output tracked, a license holder named, result
  hashes matching the code.

The project:

- CI on Ubuntu and Windows with Python 3.11 to 3.14, ruff, and a wheel build whose
  installed `ucli` runs an engine-free smoke test and `ucli demo`.
- `LICENSE` (MIT), `NOTICE`, `SECURITY.md`, `CODE_OF_CONDUCT.md`, `CITATION.cff`, issue
  forms and a pull request checklist.
- `.gitattributes`: text files are stored and checked out with LF line endings.

### Changed

- README, CONTRIBUTING, CLAUDE.md and the guides rewritten for the new direction.

After the held-out run was scored (a review of the release found these; the page's
provenance line names the measured files that have changed since the run):

- The pilot's scorer counts a model turn once. The agent harness also logs a message again
  when it is re-sent inside a later request, and those rows had been counted as turns. All
  three runs were scored again: token counts, costs, tool calls and verdicts are as first
  scored, turn counts are lower, and each result file says so under `provenance.scored_again`.
- Tool results are counted the same way under every setup: each call records the characters
  the tool returned and the characters that reached the agent (pages it asked for included),
  and a result the gateway cut to its limit counts in full as returned. The benchmark page
  reports what reached the agents.
- The pilot's client reads the answer given to `done` from standard input as well as from
  its arguments. In the held-out run two agents piped their answers in, and both checks
  received an empty answer; the one whose check reads the answer failed, and that trial stays
  a failure.
- The pilot's lane server answers only its own client: it refuses a request with an `Origin`
  header, another `Host`, or a body that is not sent as JSON, and trial ids are no longer
  drawn from the plan's seed.
- `ucli bench pilot templates --earlier-plugin-dir` builds the template the "before the
  fixes" setup runs on, from an earlier copy of the plugin with the instruction of that time.
- The gateway no longer tells an agent that the editor "did not run" a `call_tool` that
  timed out or got a server error: it says the outcome is unknown and to check the editor
  first. Its `where_used` and `depends_on` replies label the paths they list as project data.
- The project instruction `ucli setup` writes has no curly braces: Unreal's config reader
  drops them, so the instruction is now the one the editors of the held-out run served.
- `ucli setup --dry-run` writes nothing anywhere: after a regular install it used to put the
  per-user copy of the plugin together while saying nothing was written. Setup now says what
  it writes outside the project and which entries hold paths of this machine, and does not
  add a second prompt hook when the user's own settings already run one.
- `ucli doctor` recognizes the hook in the form setup writes it (it reported none and
  advised adding a second), and warns when two hooks would both add a pack.
- `ucli uninstall` acts only on the files setup itself writes, whatever paths its record
  names, refuses a record written for another project, and removes the shared plugin copy
  once no listed project loads it.
- The commands setup writes start Python with `-P`, so a `ucli.py` or `json.py` lying in a
  project folder cannot run in place of the package when a client starts the hook, the
  guard or the gateway there. Setup's own probe of a Python ignores the working folder too.
- `ucli call` and `ucli py` read piped input as UTF-8 whatever the console code page, and
  the help shows a form of the JSON argument for each Windows shell.
- CI: the package job compared `ucli --version` with a string it no longer prints and never
  ran `ucli demo`; both steps are corrected, and the job now runs setup, doctor and
  uninstall from the installed wheel.
- Phone-width charts wrap their subtitles and labels instead of cutting them, and the two
  renamed setups read "Python path (instructed)" and "UnrealCLI route call (before the
  fixes)" on the benchmark page, in the charts and in the README.

### Removed

- The UE 5.7 C++ bridge plugin (UCLIBridge), its Node MCP server, recipes and docs left
  the main branch. They remain in the git history at the tags `v0.1.0` and `v0.2.0`. The
  bridge's command registry and the reviewed coverage table moved to `evals/legacy/`.
- The CI job for the Node server.

## [0.2.0] - 2026-03-26

This release and the one before it are the UE 5.7 bridge; their code is at the tags
`v0.2.0` and `v0.1.0`.

### Added
- C++ plugin: the 25 remaining stubs implemented (AI, Foliage, Chaos, Water, Render) and
  new commands for behavior trees, UMG, Sequencer, Niagara, data layers, level instances
  and actor folders, bringing the bridge from 285 to 323 commands
- Transaction support in the plugin (BeginTransaction / EndTransaction)
- MCP server: a ninth tool (unreal_editor: process management with crash detection), 4 more recipes
  (camera-rig, combat-encounter, lighting-mood, material-library), transactional batches
  in the recipe engine
- ESLint and Prettier, unit tests for registry loading and transport, a registry count
  check
- CI across Node 20, 22 and 23 on Ubuntu and Windows, with typecheck, lint, audit and
  registry validation steps
- CHANGELOG, CONTRIBUTING, a troubleshooting guide and a recipe guide

### Changed
- Command and tool counts corrected throughout the docs (285 to 323 commands, 8 to 9 tools)

## [0.1.0] - 2026-03-20

### Added
- Initial release of UnrealCLI with 285 bridge commands across 24 domains
- 8 MCP tools: unreal_call, unreal_engine_call, unreal_read_property, unreal_write_property, unreal_verify_asset, unreal_discover, unreal_batch, unreal_recipe
- Recipe engine for multi-step workflows with interpolation syntax
- 6 pre-built recipes: weather_system, third_person_character, pbr_master_material, ai_enemy, cinematic_sequence, game_hud
- UCLIBridge C++ plugin with structured error responses (ok/value/error/hint)
- Direct access to 11,540+ engine UFUNCTIONs via Remote Control
- Auto-generated registry from C++ UFUNCTION metadata
- Asset verification after creation steps
- Structured error envelopes with hint fields for LLM self-correction

### Fixed
- Trailing-slash crash in all PackagePath parameters: paths like `/Game/Maps/` no longer cause assertion failures
- Safety nets for MCP server: verify writes read back the value to detect silent failures, validate parameter names against registry before sending, unwrap structured envelopes to surface errors
- CI configuration: npm commands now run in the correct mcp-server directory

[Unreleased]: https://github.com/Hengtime1012/UnrealCLI/compare/v0.3.0...HEAD
[0.3.0]: https://github.com/Hengtime1012/UnrealCLI/compare/v0.2.0...v0.3.0
[0.2.0]: https://github.com/Hengtime1012/UnrealCLI/compare/v0.1.0...v0.2.0
[0.1.0]: https://github.com/Hengtime1012/UnrealCLI/releases/tag/v0.1.0
