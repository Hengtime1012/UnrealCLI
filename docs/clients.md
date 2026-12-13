# UnrealCLI in any MCP client

`ucli mcp` is a small MCP server (the gateway) that any MCP client can start. It lists
UnrealCLI's own tools, answered from the project index on your machine, next to Unreal's
four tool-search tools, which it forwards to the editor unchanged. `ucli setup` writes it
into your client's config in one command, and `ucli uninstall` takes it out again.

```
pipx install git+https://github.com/Hengtime1012/UnrealCLI       # or uv tool install, or pip install
ucli setup --project C:/Games/Arena/Arena.uproject --dry-run   # see every change first
ucli setup --project C:/Games/Arena/Arena.uproject
ucli index --project C:/Games/Arena/Arena.uproject    # a headless editor run, no window; close the editor first
ucli doctor --project C:/Games/Arena/Arena.uproject   # checks the pieces, prints a fix for what is missing
```

Then start your client in the project folder. With Claude Code, approve the `unrealcli`
server when it asks; restart the editor so it loads the UnrealCLI plugin. Setup does not
build the index, which takes a headless editor run; it prints the `ucli index` command when
the index is missing.

## What `ucli setup` writes

For Claude Code (the default), four changes, each only if it is not already there:

| File | Change |
|---|---|
| `.mcp.json` | the gateway as the `unrealcli` MCP server |
| `.claude/settings.local.json` | the prompt hook (`ucli hook`); with `--guard`, the `call_tool` guard too |
| `<Game>.uproject` | the UnrealCLI plugin enabled, and `AdditionalPluginDirectories` when the plugin is not inside the project |
| `Config/DefaultGame.ini` | the route instruction, which the editor sends to every client that connects to it directly |

Every change is shown as a diff before anything is written; `--dry-run` stops there and
writes nothing at all. Running setup again changes nothing. Files keep their own style:
indentation, line ends, byte order mark and final newline. Outside the project folder,
setup writes a client's user-level config only with `--user`. After a regular install it
also puts the plugin files together in a per-user cache folder that every project set up
from that install shares, and lists the project in `plugin-projects.json` there; it says
so when it does ([unreal-plugin.md](unreal-plugin.md#install)).

What setup wrote, with each file's bytes from before, is recorded in
`<Project>/Saved/UnrealCLI/setup.json`. `ucli uninstall --project <Game.uproject>` reads it,
newest change first: a file nobody has touched since gets its old bytes back (or is deleted,
with the folders setup made for it, if setup created it); a file that was edited since
loses only UnrealCLI's entries and keeps everything else. The shared per-user copy of the
plugin files is removed too, once no project listed in `plugin-projects.json` still loads
it. Without that record, uninstall does nothing: remove the `unrealcli` entries by hand.

Commands are written as an absolute Python with `-P -m ucli`, so they do not depend on `PATH`.
`-P` (Python 3.11 and newer) keeps the folder a client starts the command in, the project,
off Python's import path, so a `ucli.py` or `json.py` lying in a project cannot run in its place.
The entries setup writes into the project therefore hold paths that exist only on this
machine (the Python; for the gateway, the project and the index; in the `.uproject`, a
plugin folder outside the project). Setup lists them after the diffs and says to keep them
out of version control: each person runs setup for their own. To share the plugin through
the repository instead, copy it into the project's `Plugins/` folder; setup then only
enables it.

If the Python that setup writes cannot import this copy of `ucli` by itself (a checkout
that was never installed with `pip install -e .`), setup says so, gives MCP entries
`"env": {"PYTHONPATH": "<checkout>/plugin/UnrealCLI/Content/Python"}`, and gives hooks a
`-c` bootstrap that puts that folder on the path, since hooks have no `env` field.

| Option | |
|---|---|
| `--client claude\|codex\|cursor\|gemini\|desktop` | the client to configure; repeat it for several (default `claude`; `desktop` is Claude Desktop) |
| `--user` | write a client's user-level config when the project has none (the only place Claude Desktop reads). Without it, no client config outside the project folder is written |
| `--guard`, `--allow-reads` | add the Claude Code `call_tool` guard (see below); with `--allow-reads` it lets read-only editor tools run without asking |
| `--name NAME` | the server's name in client configs (default `unrealcli`) |
| `--db PATH`, `--mcp URL` | the index the gateway reads, and the hooks too when you pass it; pin the editor's MCP URL (default: found at run time) |
| `--python PATH`, `--plugin-dir PATH` | the Python clients run `ucli` with (default: the one running setup); the `plugin/UnrealCLI` folder to enable (default: the checkout's, or the copy a regular install puts together in a per-user cache folder) |
| `--no-hook`, `--no-plugin`, `--no-instructions` | leave out the prompt hook; the `.uproject` and `DefaultGame.ini`; only `DefaultGame.ini` |
| `--force` | replace an existing server entry of the same name (uninstall puts the old one back) |

Setup never overwrites what is already there. An entry of the same name with other
settings, existing MCP project instructions in `DefaultGame.ini`, or a `ucli hook` already
registered in `.claude/settings.json` are reported under "By hand", with what to do.

## The gateway: `ucli mcp`

| Tool | Answered from | What it does |
|---|---|---|
| `route` | the project index | the user's request in their own words: candidate editor tools as compact signatures, the assets it names with their object paths, an example call. Lookup questions ("what uses T_Rock_D?") get the answer from the index |
| `find_tools` | the project index | keywords, pure retrieval: at most `max_tools` (1 to 20) matching tools |
| `where_used`, `depends_on` | the project index | references of an asset (name or package path), up to `depth` hops (1 to 6), with when the index was built |
| `more` | this process | the next part of a result that was cut for length |
| `list_toolsets`, `describe_toolsets`, `describe_tools`, `call_tool` | the editor | Unreal's own tool search, forwarded unchanged |

`route` and `find_tools` are the same as the UnrealCLI editor plugin's tools of those
names, read from the local index instead of the editor's; their packs point at
`find_tools` when nothing fits. The gateway never asks the editor for project data, so what
the plugin answers live is answered here from the snapshot: an actor named by its label is
found in the index's record of the level open at export, and a question about what uses
what gets the index's answer, with the time the index was built and the live call that
checks it.

The server's instructions tell the model to call `route` first, to try `find_tools`
before `list_toolsets`, and that candidates can be wrong. They stay short: Claude Code cuts
server instructions after 4,096 characters (2,048 before v2.1.296), per its
[MCP documentation](https://code.claude.com/docs/en/mcp).

**Without the editor.** The editor is connected on the first call that needs it, not at
startup, so a client starts the gateway at once whether the editor runs or not. The local
tools never need it. Until the editor answers, its four tools are listed with UnrealCLI's
own descriptions, and calling them says the editor is not reachable. The editor's address
is `--mcp`, else `UCLI_MCP_URL`, else the running editor that has `--project` open, else
`http://127.0.0.1:8000/mcp`; it is looked up again on each new connection, so an editor
started later, or on another port, is found. Addresses off this machine are refused unless
`--allow-remote` is given. Unreal's own project instructions are not forwarded, since the
editor is not contacted at startup.

**Restarts.** When the editor says the session is gone (HTTP 404) or refuses the
connection, the gateway starts a new session and makes the call once more: neither case
can have run the tool. When a connection drops in the middle of `call_tool`, the editor
may already have run it, so the call is not repeated and the reply says so.

**The result budget.** A text result longer than `--max-result-chars` (default 20,000;
`0` turns it off) is cut at a line break, and its last line says how many characters
remain and gives a cursor:

```
[unrealcli: cut at <end> of <total> characters; <rest> remain. Call more with cursor "<id>.<end>" for the next part.]
```

`more` with that cursor returns the next part, cut the same way. A single engine result
can run to tens of thousands of characters, and without a cut all of it would go into the
model's context at once; Claude Code, for example, saves a result over 50,000 characters to
a file instead ([docs](https://code.claude.com/docs/en/mcp)). A cut result loses its
`structuredContent`, unless the tool declares an output schema, which requires it. The
last 16 cut results are kept, in memory, for the life of the server process. Results with
images pass as they are.

| Option | |
|---|---|
| `--project PATH` | the `.uproject` (or its folder): the default index, and which editor to connect to |
| `--db PATH` | the index (default `UCLI_DB`, else `<Project>/Saved/UnrealCLI/graph.db`) |
| `--mcp URL`, `--allow-remote` | the editor's MCP URL; allow one off this machine |
| `--no-editor` | serve UnrealCLI's tools only, for a client already connected to the editor |
| `--max-result-chars N` | the result budget (default 20000, 0 = off) |
| `--timeout SECONDS` | how long one editor call may take (default 600) |

### Protocol

stdio only: one JSON-RPC 2.0 message per line on stdin and stdout, UTF-8, with every
non-ASCII character escaped on output. Only MCP messages reach stdout; logs go to stderr,
which most clients keep in their MCP log. Both eras of the protocol are served, as the
[MCP specification](https://modelcontextprotocol.io/specification/versioning) describes for
a server that supports both:

- **Per-request (2026-07-28).** Each request names its version in
  `_meta["io.modelcontextprotocol/protocolVersion"]` and must carry
  `io.modelcontextprotocol/clientCapabilities` (else `-32602`). `server/discover` returns the
  versions, capabilities and instructions. Results carry `resultType: "complete"` and
  `_meta["io.modelcontextprotocol/serverInfo"]`; `tools/list` adds `ttlMs` and
  `cacheScope`. An unknown version gets `-32022` with the supported versions.
- **Handshake (2025-11-25, 2025-06-18, 2025-03-26, 2024-11-05).** `initialize` returns the
  requested version when it is one of these, else 2025-11-25, with the `tools` capability,
  server info and instructions; `notifications/initialized` follows.

Methods: `initialize`, `server/discover`, `ping`, `tools/list` (one page) and `tools/call`.
An unknown tool or params that are not an object get `-32602`, an unknown method `-32601`,
a line that is not JSON `-32700`, any other malformed message `-32600`; the server answers
and reads on. Tool failures, the editor's included, are results with `isError: true`.

Not supported: resources, prompts, completion and logging; `subscriptions/listen` and
list-changed notifications (the tool list changes once, when the editor first answers: a
client that cached the earlier list keeps UnrealCLI's descriptions of the editor's four
tools, which call the same way); progress notifications; requests from the server to the
client (sampling, elicitation, roots) and `input_required` results; JSON-RPC batches; and
any transport but stdio. `notifications/cancelled` drops the reply to that request, but an
editor call already sent runs to its end. `tools/call` requests run on up to four worker
threads, so `ping` and `tools/list` are answered during a long editor call; the editor
itself runs one call at a time.

## Claude Code

`ucli setup --project <Game.uproject>` writes this to `.mcp.json` (paths are your own):

```json
{
  "mcpServers": {
    "unrealcli": {
      "type": "stdio",
      "command": "C:/Python312/python.exe",
      "args": ["-P", "-m", "ucli", "mcp", "--project", "C:/Games/Arena/Arena.uproject",
               "--db", "C:/Games/Arena/Saved/UnrealCLI/graph.db"]
    }
  }
}
```

and this to `.claude/settings.local.json` (with `--guard`, the `PreToolUse` entry too):

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "C:/Python312/python.exe",
                     "args": ["-P", "-m", "ucli", "hook"] } ] }
    ],
    "PreToolUse": [
      { "matcher": "^mcp__.+__call_tool$",
        "hooks": [ { "type": "command", "command": "C:/Python312/python.exe",
                     "args": ["-P", "-m", "ucli", "guard"],
                     "timeout": 15 } ] }
    ]
  }
}
```

Neither names an index: each reads `UCLI_DB` or finds the project's index from the
session's folder, and the hook falls back to the editor plugin's index when there is none
([claude-code-hook.md](claude-code-hook.md#which-index-it-reads)). Given `--db <path>`, setup
adds `--db <path>` to both, which turns that fallback off. With `--allow-reads`, the guard's
arguments end with `--allow-reads`.

What works: the gateway's tools, with `route` marked `anthropic/alwaysLoad` so Claude
Code shows it from the start instead of behind its own tool search; the
[prompt hook](claude-code-hook.md), which adds a pack to each prompt that names something in
the editor (the instructions tell the model to use a pack already in the conversation
rather than call `route` again); and the guard. Claude Code asks once before it uses a
server from `.mcp.json`. Start it in the project folder, where `.mcp.json` and `.claude/`
are. If `.mcp.json` also connects to the editor directly (the entry the editor's Model
Context Protocol settings generate), the four tool-search tools are listed twice; setup
points this out, and either entry can go.

The hooks are written in exec form (`command` plus `args`, no shell), as
[Claude Code's hook reference](https://code.claude.com/docs/en/hooks) describes, so paths
with spaces need no quoting.

## Codex CLI

Codex reads MCP servers from `~/.codex/config.toml`, and from `.codex/config.toml` in a
project it trusts ([docs](https://developers.openai.com/codex/mcp)). Setup writes the
project file when it exists, the user file with `--user`, and otherwise prints:

```toml
[mcp_servers.unrealcli]
command = "C:/Python312/python.exe"
args = ["-P", "-m", "ucli", "mcp", "--project", "C:/Games/Arena/Arena.uproject", "--db", "C:/Games/Arena/Saved/UnrealCLI/graph.db"]
tool_timeout_sec = 600
```

`tool_timeout_sec` is raised from Codex's default of 60 seconds because editor work can
take longer. `codex mcp add unrealcli -- <python> -P -m ucli mcp --project <Game.uproject>` is
the same without the timeout. Codex cannot run the prompt hook; the model reaches the
router through `route`.

## Cursor

Cursor reads `.cursor/mcp.json` in the project and `~/.cursor/mcp.json`
([docs](https://cursor.com/docs/mcp)). Setup writes the project file when it exists, the
user file with `--user`, and otherwise prints:

```json
{
  "mcpServers": {
    "unrealcli": {
      "type": "stdio",
      "command": "C:/Python312/python.exe",
      "args": ["-P", "-m", "ucli", "mcp", "--project", "C:/Games/Arena/Arena.uproject", "--db", "C:/Games/Arena/Saved/UnrealCLI/graph.db"]
    }
  }
}
```

## Gemini CLI

Gemini CLI reads `mcpServers` from `.gemini/settings.json` in the project and from
`~/.gemini/settings.json` ([docs](https://geminicli.com/docs/tools/mcp-server/)). Setup
writes the project file when it exists, the user file with `--user`, and otherwise prints
the entry: the Cursor one without `"type"`. Gemini CLI adds a server's instructions to its
system instructions and names its tools `mcp_unrealcli_<tool>`; keep underscores out of
`--name`, which its policy rules read as a separator.

## Claude Desktop

Claude Desktop reads only its own file: `%APPDATA%\Claude\claude_desktop_config.json` on
Windows, `~/Library/Application Support/Claude/claude_desktop_config.json` on macOS,
`~/.config/Claude/claude_desktop_config.json` on Linux
([docs](https://modelcontextprotocol.io/docs/develop/connect-local-servers)). That is outside
the project, so setup writes it only with `--user`; otherwise it prints the entry (the
Cursor one without `"type"`). Restart Claude Desktop after the change. The gateway's stderr
lands in `mcp-server-unrealcli.log` in Claude's log folder.

## Any other MCP client

Start the gateway over stdio as

```
<python> -P -m ucli mcp --project <Game.uproject>
```

with `PYTHONPATH=<checkout>/plugin/UnrealCLI/Content/Python` in its environment if that
Python does not have the package installed. For a client that already connects to the
editor's MCP server itself, add `--no-editor` to get UnrealCLI's tools without a second copy
of the editor's.

## The `call_tool` guard (Claude Code)

Unreal's MCP server sends every editor tool through one MCP tool, `call_tool`. Claude Code's
permission rules see only that name, so allowing `call_tool` once allows every editor tool,
including the ones that delete assets. `ucli guard`, a `PreToolUse` hook on `call_tool`,
reads which tool a call is about to run and that tool's access mode from the index:

| The tool is | The guard answers |
|---|---|
| `write` or `execute` in the catalog | `ask`: the user confirms, even when `call_tool` is allowed |
| not in the index, or there is no index | `ask` |
| `read` | nothing (the usual rules decide); with `--allow-reads`, `allow` |
| not shaped like Unreal's `call_tool` (no `toolset_name` and `tool_name`) | nothing |

It never answers `deny`, and it exits with status 0 whatever happens, a bad argument or a
broken event included (status 2 would block the call). In `bypassPermissions` mode it
stays silent. Claude Code still applies its own deny and ask rules whatever a hook
answers. `UCLI_GUARD=off` disables it.

## Troubleshooting

- **See what the server does.** Run the command from the client's config in a terminal: it
  logs to stderr and reads JSON-RPC from stdin, so `{"jsonrpc":"2.0","id":1,"method":"tools/list"}`
  followed by Enter lists the tools.
- **"No UnrealCLI project index".** Build it: `ucli index --project <Game.uproject>`.
- **"The Unreal Editor's MCP server is not reachable".** Start the editor with the project
  open and its MCP server on, or pass `--mcp <url>` when it listens elsewhere. The local
  tools keep working meanwhile.
- **The hook or the guard does nothing.** `UCLI_HOOK` or `UCLI_GUARD` set to `off`, or
  Claude Code started outside the project folder, where it does not read
  `.claude/settings.local.json`.

## What was checked, and how

Message shapes follow the MCP specification's pages on
[versioning](https://modelcontextprotocol.io/specification/2026-07-28/basic/versioning),
[stdio](https://modelcontextprotocol.io/specification/2026-07-28/basic/transports/stdio),
[`server/discover`](https://modelcontextprotocol.io/specification/2026-07-28/server/discover)
and [tools](https://modelcontextprotocol.io/specification/2026-07-28/server/tools) for
2026-07-28, and on the
[lifecycle](https://modelcontextprotocol.io/specification/2025-11-25/basic/lifecycle) for
2025-11-25. The hook input and output follow
[Claude Code's hook reference](https://code.claude.com/docs/en/hooks). Each client's config
location and format comes from the documentation linked in its section.

Tested (`tests/test_gateway.py`, `tests/test_setup_guard.py`), with no editor and no client:
the gateway against an in-process fake of Unreal's MCP server (the editor's definitions
listed verbatim, results forwarded verbatim, the result budget and `more`, a new session
after HTTP 404 and after a refused connection, a call dropped midway not repeated, an
editor that is down or starts later); the stdio server in both protocol eras, malformed
input, cancellation and a `ping` during a long call; a whole client session over real pipes
to a child process; setup followed by uninstall leaving every file and folder byte for byte
as it was, across all five clients, user-level files included; the hook commands setup
writes, run exactly as written; and the guard's answers and exit status.

Measured (CLI harness): the multi-task end-to-end pilot has a gateway setup, in which the
gateway's own code (the `Gateway` class, called in-process by the pilot's lane server) sits
between agents and real headless editors, and the agents' prompt carries the gateway's
instructions and tool list as a client would hold them. All multi-task statistical intervals,
how often those agents called `route`, and what the result budget did to what came back are
on [the benchmark page](benchmarks.md#end-to-end).

Smoke-tested and measured live (`N = 1` case study): the `ucli setup`, `ucli index`,
`ucli doctor` and `ucli uninstall` cycle ran from a wheel install on a UE `5.9.0-61469031`
sandbox project. Against a headless `5.9.0-61469031` editor, `ucli mcp` was checked over real
stdio pipes in both protocol eras (`2025-11-25` handshake and `2026-07-28` per-request,
including the 20,000-character result budget and `more` cursor on `list_toolsets` and
forwarded `call_tool`), and both `ucli mcp` (negotiating `2026-07-28`) and the exec-form
`UserPromptSubmit` hook (`ucli hook`) written by `ucli setup` were smoke-tested live in
Claude Code `2.1.337` (`claude -p --mcp-config .mcp.json`, alongside Epic's
`unreal-engine-skills-for-claude-code` `SessionStart` hook). The hook injected a pack on an
Unreal prompt and stayed silent on `"git status"`; the gateway forwarded `call_tool` to the
editor and served `route` and `find_tools`. Both the stdio gateway alone and the default
`ucli setup` stack (gateway plus the live `UserPromptSubmit` prompt hook) were then
benchmarked live in Claude Code `2.1.337` (`claude-opus-5-5`, `--effort high`, pure MCP
`--tools ""`) against Unreal's HTTP tool search on a 7-subsystem, 16-check UE
`5.9.0-61469031` task (`evals/tasks/live_long/trial-beacon-stage/`); `N = 1` per setup gives
no statistical interval, and full numbers and limits are in
[Live Claude Code long-task case study](benchmarks.md#live-claude-code-long-task-case-study).

Not done: Codex CLI, Cursor, Gemini CLI and Claude Desktop have not been run live (only their
documentation was checked). Inside Claude Code, `ucli guard` (`PreToolUse`) and interactive
`.mcp.json` server approval were not tested live. Multi-task live benchmarks (with statistical
intervals, with Claude Code's built-in coding tools enabled rather than `--tools ""`, or in
any other MCP client) have not been run.
