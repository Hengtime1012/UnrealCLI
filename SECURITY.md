# Security

## Reporting a vulnerability

Please report security problems privately, through GitHub's private vulnerability
reporting: open the repository's **Security** tab and choose **Report a vulnerability**.
Do not open a public issue, pull request or discussion for a security problem.

A useful report says what you ran, what happened, what you expected, and includes the
output of `ucli --version` and your operating system. This project is maintained by one
person, so a first reply can take a few days. Once a fix is released, the advisory is
published with credit to the reporter, unless you ask not to be named.

Problems in Unreal Engine itself, including its MCP server and toolsets, belong to Epic
Games. Report those to Epic; if UnrealCLI makes one worse, report that part here too.

## Supported versions

Security fixes go to the main branch, and to the latest release when that release is version
0.3.0 or later. Versions 0.1.0 and 0.2.0 (the Unreal Engine 5.7 bridge, kept in the git
history) are not maintained. UnrealCLI is a research prototype.

## What UnrealCLI touches

UnrealCLI has no telemetry and no account. These are the places where it reads, writes,
listens or connects, and what each one trusts.

**A local SQLite index.** `ucli index` writes the knowledge graph to
`<Project>/Saved/UnrealCLI/graph.db` (or to `--db` or `UCLI_DB`); the in-editor toolset
writes `<Project>/Saved/UnrealCLI/editor_graph.db`. It holds your engine's tool catalog
and your project's asset names, classes and paths. Build your own: do not open a graph
file someone else sent you, and do not share yours, because it contains Epic's licensed
text.

**A prompt hook that runs on every prompt.** Where you register `ucli hook` as a Claude
Code `UserPromptSubmit` hook, it runs on every prompt in that project. It reads the prompt
and the local index, may add context, and never blocks, rewrites or answers a prompt; any
error makes it print nothing. It opens no network connection. It keeps per-session state
(which tools it already sent) in a folder only your account may read: `%TEMP%\ucli_hook`
on Windows, where the temp folder is already per user, and elsewhere
`$XDG_CACHE_HOME/ucli/hook` (by default `~/.cache/ucli/hook`; with no home folder,
`ucli_hook-<uid>` in the temp directory), which it creates closed to other accounts and
does not use when another account owns it or when it is a link. It prints project asset
names and paths only when they are plain identifiers (letters, digits, `_`, `-`, `.`) and
content paths, so an odd asset name cannot add punctuation or line breaks to the model's
context; a plain-word name is still printed as it is. `UCLI_HOOK=off` turns it off.

**An in-editor toolset that answers any MCP client on this machine.** The plugin
registers `unrealcli.Router` with the engine's Toolset Registry. The editor's MCP server
then offers it to every client that can reach that server; the toolset has no access
control of its own. Four of its tools are declared read-only, but the first call that
needs the index, and the first after the index goes out of date, builds it and writes
`Saved/UnrealCLI/editor_graph.db`; `refresh` rebuilds it on request. No tool changes
project content. Replies are size-limited: a pack by its length, a reference answer by the
number of entries it lists.

**A gateway that forwards to the local editor.** `ucli mcp` is an MCP server that an MCP
client starts as a child process and talks to over stdin and stdout; it opens no port. It
answers `route`, `find_tools`, `where_used` and `depends_on` from the local index, and
forwards `list_toolsets`, `describe_toolsets`, `describe_tools` and `call_tool` to the
editor's MCP server unchanged, through the client described below. It adds no access
control of its own: whatever the client asks for through `call_tool`, the editor runs, with
the editor's full access. A `call_tool` request whose connection drops midway is not sent
again, since the editor may already have run it. Results it cut for length are kept in the
process's memory for `more` until it exits. Its logs go to stderr, which most clients keep in
their MCP log.

**An MCP client that refuses addresses off this machine.** `ucli index --mcp`, `ucli mcp`,
`ucli call`, `ucli py`, `ucli doctor`, `ucli bench capture`, `ucli bench verify-graph` and
`ucli bench pilot` talk to the editor's MCP server. The client accepts only `localhost` and
loopback addresses. `ucli index --mcp`, `ucli mcp`, `ucli call` and `ucli py` take
`--allow-remote` to lift that for one run; the other four have no such option. The client
never uses a system proxy, never follows a redirect, and accepts only a reply that answers
the request it sent.

**Commands that act in the editor.** `ucli call` runs one editor tool and `ucli py` runs
Python inside a running editor through the engine's Python tool; both can change and save
the project, as the tool or the code says. They run only what you pass them.

**Setup, which edits project and client files.** `ucli setup` writes the gateway into MCP
client configurations, the prompt hook (and, with `--guard`, the `call_tool` guard) into
`.claude/settings.local.json`, the plugin into the `.uproject` and the route instruction into
`Config/DefaultGame.ini`. It shows every change as a diff before writing, and with
`--dry-run` writes nothing at all. It writes no client configuration outside the project
folder unless you pass `--user`, and does not overwrite an entry it did not write unless you
pass `--force`; after a regular install it also puts the plugin files together in the
per-user folder described below and lists the project in `plugin-projects.json` there. It
records each file's earlier bytes in `<Project>/Saved/UnrealCLI/setup.json`, which
`ucli uninstall` reads to put them back; that record holds copies of the files it changed,
user-level client configurations included. The entries it writes into the project hold
paths of this machine (the Python that ran setup, the project, the index, a plugin folder
outside the project), which can include your user name; setup lists them and says to keep
them out of version control.

**A doctor that only reads.** `ucli doctor` reads the project, its configuration, the index
and Claude Code's settings files. When something listens at the editor's MCP address on this
machine, it sends an MCP `initialize` to learn the server's name and instructions. It writes
nothing.

**A guard that can only ask.** `ucli guard`, an opt-in Claude Code `PreToolUse` hook, reads
which editor tool a `call_tool` is about to run and answers `ask` for one that changes
something, is unknown or has no index; with `--allow-reads` it answers `allow` for a tool the
index lists as read-only. It never answers `deny` and always exits 0, so Claude Code's own
rules still decide. It is a convenience, not a security boundary: it trusts the index's
access modes, which come from the engine. `UCLI_GUARD=off` turns it off.

**Plugin files in a per-user folder.** After a regular install (pip, pipx, uv tool), the
package puts the plugin files it carries together in a per-user cache folder
(`%LOCALAPPDATA%\UnrealCLI` on Windows, `~/Library/Caches/UnrealCLI` on macOS,
`$XDG_CACHE_HOME/unrealcli` elsewhere, or `UCLI_CACHE_DIR`). A project that `ucli setup` or
`ucli sandbox` points at that folder loads its Python into the editor, so anyone who can write
to it can run code in your editor. Keep `UCLI_CACHE_DIR`, if you set it, in a folder only your
account can write. The projects that `ucli setup` or `ucli sandbox` points at the copy are
listed in `plugin-projects.json` in that folder, and `ucli uninstall` removes the copy once
none of them loads it.

**The editor's MCP server, which has no authentication.** This server is Epic's, not part
of UnrealCLI. In the Unreal Engine 5.9 Preview build this project was tested with, it
listened on `127.0.0.1:8000` and asked for no credentials. Any program on the machine,
under any account, can call any tool it exposes, including the tool that runs Python in
the editor, and so can read or change your project and run code as you. UnrealCLI cannot
change that. Turn the server off when you do not need it, never expose its port beyond
the machine (port forwarding, a tunnel, a bind to every interface), and do not run it on
a machine shared with people you do not trust.

**Headless editor runs.** `ucli index --project` and `ucli bench pilot` start the editor
without a window (`-AgentMode -nullrhi`, with the crash reporter off).
Opening a project runs its code (plugins, Blueprints, startup scripts) just as opening it
in the editor would: do not index a project you do not trust.

**Optional network use, only when you ask for it.**

- `ucli vectors build` downloads an embedding model once, from Chroma's public storage, and
  unpacks nothing unless the file matches the SHA-256 in `ucli/vectors.py`. The model then runs
  on this machine; no request or tool text is sent anywhere. The index it writes
  (`graph.vectors.db`) is derived from engine text: do not share it.
- `--tokenizer anthropic` sends the text being measured to Anthropic's `count_tokens`
  endpoint with your own API credentials (needs the `anthropic` extra).
- `ucli bench routing --learned-url URL` (or `UCLI_LEARNED_URL`) sends each evaluation
  request, with a shortlist of candidate tools, to the URL you give. This experimental
  client (`ucli/learned.py`) does not check that the URL is on this machine: point it only at
  a server you run.
- `ucli bench pilot serve` runs a lane server on `127.0.0.1` with no authentication,
  for the length of a pilot run.
