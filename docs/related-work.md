# Related work, and where this project sits

As of December 2026. Nothing here is a new idea: UnrealCLI applies tool retrieval, grounding
in structured project data and progressive discovery to one large tool catalog, and measures
the result next to simpler setups. Every external claim below links the page it comes from;
the numbers are the sources' own, not measured here.

## What the engine itself ships

Unreal Engine 5.9 is a Preview, and its agent features overlap this project in several places.

- **Unreal MCP** ([docs](https://dev.epicgames.com/documentation/en-us/unreal-engine/unreal-mcp-in-unreal-editor)),
  marked Experimental: tool search is on by default and exposes four meta-tools
  (`list_toolsets`, `describe_toolsets`, `describe_tools`, `call_tool`); switching it off
  lists every tool up front. The page does not describe a search by query, and it says the
  server has no authentication layer.
- **Python with agents** ([docs](https://dev.epicgames.com/documentation/unreal-engine/using-python-with-ai-agents-in-unreal-engine)):
  `execute_python` runs a script in the editor, `search_symbols`, `get_symbol` and
  `grep_stubs` look up the Python API, and a script can call other tools with
  `await call_tool(name, **arguments)`. For many edits, the page says to have the agent write
  and run one script instead of making many separate tool calls.
- **Semantic Search** ([docs](https://dev.epicgames.com/documentation/unreal-engine/semantic-search-in-unreal-engine)),
  Experimental: an AI search mode in the Content Browser over some asset types, through a
  provider with an OpenAI-compatible API. The
  [release notes](https://dev.epicgames.com/documentation/unreal-engine/unreal-engine-5-9-release-notes)
  add server settings so external agents can search project content, and a **Knowledge
  Base** that lets agents query knowledge built from the live engine state or from Markdown
  files.
- **Unreal Assistant** ([docs](https://dev.epicgames.com/documentation/unreal-engine/run-external-ai-agents-in-the-unreal-assistant-panel-in-unreal-engine)):
  a panel that runs Claude Code, Codex, Cursor, OpenCode or a custom agent inside the editor,
  over the Agent Client Protocol.
- **Epic's Claude Code plugin** ([repository](https://github.com/EpicGames/unreal-engine-skills-for-claude-code-plugin)):
  three skills (`unreal-mcp`, `create-toolset` and `unreal-skill`) and a session-start hook
  that marks the folder as an Unreal project.

UnrealCLI uses the first two as they are: its packs end at Epic's meta-tools, and a pack that
offers several steps says they can run in one `execute_python` script. It does not use
Semantic Search or the Knowledge Base, and it was not compared with either. Its name grounding
is lexical, where Semantic Search matches assets by meaning.

## Provider-side tool search

- **Anthropic's tool search tool** ([docs](https://platform.claude.com/docs/en/agents-and-tools/tool-use/tool-search-tool)),
  stable: regex and BM25 variants that search tool names, descriptions, argument names and
  argument descriptions, for up to 10,000 deferred tools. The page says it typically cuts a
  multi-server setup of about 55k tokens of definitions by over 85 percent, that tool
  selection degrades past 30 to 50 loaded tools, and that a custom search (embeddings, for
  example) can return `tool_reference` blocks.
- **Anthropic, "Introducing advanced tool use on the Claude Developer Platform"**
  (2025-11-24, [post](https://www.anthropic.com/engineering/advanced-tool-use)): 58 tools from
  five MCP servers took about 55K tokens before a conversation started; tool search reduced
  token use by 85% and raised accuracy on internal MCP evaluations. Programmatic tool calling
  cut average token use on complex research tasks by 37%.
- **Claude Code** ([MCP docs](https://code.claude.com/docs/en/mcp)): MCP tool search is on by
  default, only tool names and server instructions load at session start, and there is no
  fixed per-server tool cap. A server can mark a tool to load up front
  (`anthropic/alwaysLoad`), which the gateway does for `route`.
- **OpenAI tool search** ([guide](https://developers.openai.com/api/docs/guides/tools-tool-search)):
  in the Responses API for `gpt-5.4` and later, hosted or run by the client; it advises
  namespaces of fewer than 10 functions and publishes no savings or accuracy numbers.
- **Microsoft Foundry tool search** (2026-07-29, [post](https://commandline.microsoft.com/tool-search-toolboxes-foundry/)):
  `tool_search` and `call_tool` meta-tools over a sparse lexical retrieval pipeline. It
  reports token savings above 60% at 50 tools and above 97% at 1,000, and higher recall@10
  than BM25s on ToolRet in each of three categories.
- **MCP client best practices** (2026-07-28 revision, [docs](https://modelcontextprotocol.io/docs/2026-07-28/develop/clients/client-best-practices.md)):
  progressive discovery through a `search_tools` meta-tool (keyword, embedding, subagent or
  hybrid search), several detail levels, the provider's own tool search where one exists,
  and one stable `call_tool` so prompt caches survive. Epic's four meta-tools follow the same
  catalog, inspect and execute layering, with browsing in place of search.

UnrealCLI is a retrieval layer that runs outside the model, in front of Epic's discovery
tools. The provider-side searches above search much the same text, and they work for any
server with no index to build. What UnrealCLI adds is project knowledge (which asset is which
class, which actor has which label), steps a task of a given shape needs, and skipping the
search turn. Claude Code's own tool search over the full catalog, with the engine's tool
search switched off, was not measured here; the closest setup the pilot runs is the pinned
name map.

## Code mode and the engine's Python path

- **Anthropic, "Code execution with MCP"** (2025-11-04, [post](https://www.anthropic.com/engineering/code-execution-with-mcp)):
  MCP servers presented as code APIs that the agent reads on demand, or a `search_tools`
  tool with name-only, description and full-schema detail levels. Its example goes from
  150,000 to 2,000 tokens.
- **Claude Code Code Mode** ([docs](https://code.claude.com/docs/en/code-mode)): experimental
  and off by default; the model writes JavaScript that makes several tool calls in one step.
- **Pydantic, "Code mode: make your agents 2x faster and 2x cheaper on long tasks"**
  (2026-10-28, [article](https://pydantic.dev/articles/why-code-mode-is-the-future)): 5,276
  graded runs across eight models. On long tasks cost fell 58%, wall time 51%, and success rose
  16.0 points; on small jobs code mode cost more on three of five tasks. The benchmark code is
  not public.
- **Rai, "Beyond Plain MCP: Do Decision Models and Code Mode Make Tool Use Cheaper and
  Faster?"** (arXiv 2611.19123, November 2026, [paper](https://arxiv.org/html/2611.19123)):
  on a sealed split of 42 tools, code mode used 70 to 90% fewer tokens than plain MCP for
  three open-weight agents. A fine-tuned 4B router in front of code mode was not
  significantly better than code mode alone. Removing return-shape hints cost up to 39.5
  points of success, and plain MCP failed by context overflow at 2,000 tools.

The engine's Python path is code mode for Unreal, and the pilot runs it as a setup of its own.
The paper is the closest published test of a router like this one, on a smaller catalog and
other models: it found no gain from a router in front of code mode. Packs print return types
where the engine declares an output schema, but no pilot setup hands a pack to an agent that
works through scripts, so whether a pack helps on that path is not known.

## MCP gateways

- **Stacklok MCP Optimizer**, built into its Virtual MCP Server
  ([docs](https://docs.stacklok.com/toolhive/guides-vmcp/optimizer),
  [post](https://stacklok.com/blog/mcp-optimizer-is-now-built-into-the-stacklok-platform/),
  2026-04-06): clients see `find_tool` and `call_tool` in place of the full catalog, with
  hybrid semantic and keyword search. Stacklok's own benchmark reports token reductions of 64
  to 85% per request on a 114-tool setup.

The UnrealCLI gateway (`ucli mcp`) has the same shape for one server: `route` and `find_tools`
next to the editor's four meta-tools, forwarded unchanged. It has no semantic search (vector search is a command-line extra) and
serves one editor; what it adds is the project index.

## Other Unreal MCP servers

- **ue-mcp's comparison page** ([page](https://ue-mcp.com/compare), audited 2026-11-21):
  compares 14 other Unreal MCP servers with ue-mcp, marks seven of the fifteen as keeping the
  context lean through on-demand discovery, and gives no token, cost or benchmark data. It
  counts Epic's MCP as 2,191 actions; the catalog measured on this project's benchmark page is
  smaller, and the difference was not investigated.
- **VibeUE** ([repository](https://github.com/kevinpbuckley/VibeUE)): an MCP expansion and
  editor toolset for UE 5.9 and newer that registers its services in the engine's Toolset
  Registry and says it deliberately does not duplicate the engine's general tools. It
  publishes no benchmarks.

UnrealCLI is, like VibeUE, a layer on Epic's server rather than a replacement for it. It adds
no editor operations at all.

## Published end-to-end comparisons

- **ai-game.dev, "MCP Servers for Unity, Unreal and Godot Compared: Our Test Runs"** (updated
  2026-12-01, [post](https://ai-game.dev/blog/mcp-servers-unity-unreal-godot-compared)):
  Claude Opus 5.5 in Claude Code, 12 tasks per engine, three runs each. Epic's plugin on UE
  5.8.4 passed 35 of 36 runs with 26 tool calls per run and $0.657 per success; the authors'
  own Unreal server passed 35 of 36 with 11 calls and $0.318, and after fixes made against
  the same tasks, 36 of 36 at $0.208. The authors make one of the compared servers, and the
  post links no harness, tasks or graders.
- **RQL results** ([results](https://github.com/IvanMurzak/RQL/blob/main/RESULTS.md)), from the
  same author: a query language against conventional reflection tools in a simulated game
  world (neither Unity nor Unreal), with dev, holdout and post-freeze splits. On the holdout
  (81 runs), conventional tools used 125,566 tokens and 33.98 calls per task, against 7,444
  tokens and 1.91 calls with RQL.

This project's pilot measures the same kind of outcome on Epic's 5.9 catalog, with tasks
validated by controls and a held-out task set; its results are on the
[benchmark page](benchmarks.md#end-to-end). It shares one of their main limits, a single
model, and a related one: its tasks were written by language-model agents for this project
(the held-out ones by agents that did not work on the router), not by independent users.

## Tool retrieval and graphs

- **RAG-MCP** (Gan et al., 2025, [arXiv 2505.03275](https://arxiv.org/abs/2505.03275)):
  retrieves the relevant MCP tools before the model sees them; reports over 50% fewer prompt
  tokens and tool selection accuracy rising from 13.62% to 43.13%.
- **ToolRet** (Shi et al., 2025, [arXiv 2503.01763](https://arxiv.org/abs/2503.01763)):
  retrievers that do well on standard benchmarks struggle to retrieve tools, and that lowers
  task success.
- **Graph RAG-Tool Fusion** (Lumer et al., 2025, [arXiv 2502.07223](https://arxiv.org/abs/2502.07223)):
  vector search plus a walk over tool dependencies, with large gains over plain retrieval on
  its own benchmark and on ToolSandbox.

The ToolRet finding is why this project's eval requests were written by agents that never saw
the tool text. The graph here is built from metadata the engine already has (parameter types,
the class hierarchy, the Asset Registry), not extracted by a model, and it steers retrieval
instead of adding text; the benchmark reports what it adds as an ablation. Dependencies are
followed for companion tools only, and a few at most, so they cannot crowd out direct matches.

## Routing and evaluation practice

- **Anthropic, "Building effective agents"** (2024-12-19, [post](https://www.anthropic.com/engineering/building-effective-agents)):
  routing classifies an input and directs it to a follow-up task, with an LLM or a more
  traditional classifier.
- **Semantic Router** ([repository](https://github.com/aurelio-labs/semantic-router)): routes
  requests by vector similarity or a small decision model, and returns no route below a
  confidence threshold.
- **LLMRouterBench** (Li et al., 2026, [arXiv 2601.07206](https://arxiv.org/abs/2601.07206)):
  under unified evaluation, several recent routing approaches, commercial routers included,
  fail to reliably beat a simple baseline.
- **AI Agents That Matter** (Kapoor et al., 2024, [arXiv 2407.01502](https://arxiv.org/abs/2407.01502)):
  agent benchmarks should weigh cost next to accuracy and need held-out sets.

The decision engine is the rule-based end of that range, with an explicit abstain path. It
suggests a model tier and nothing acts on it: picking a model was not evaluated here, and the
literature says a simple baseline is hard to beat. The evaluation follows the last two points:
a strong simple baseline next to every retrieval number, held-out splits, and end-to-end cost
from the API's own token counts.

## Where this project is weaker, or redundant

- **Retrieval.** Lexical by default, with optional [vector search](vector-search.md). The benchmark page compares the router with the
  strongest simple baseline on requests it was not tuned on; read that comparison before
  assuming the router adds retrieval quality.
- **Against provider tool search.** Not measured: neither Anthropic's tool search tool nor
  Claude Code's own over the engine's full catalog.
- **Against code mode.** The pilot runs the engine's Python path on its own, but not combined
  with packs, and the one published test of a router in front of code mode found no gain.
- **Against the engine's newer features.** Semantic Search and the Knowledge Base were not
  compared.
- **Redundant if** the engine's tool search learns to search by query with the project's
  assets in view, or if agents move to scripts and discovery stops mattering; and redundant
  wherever the end-to-end results on the benchmark page show no gain over Unreal's own tool
  search.
