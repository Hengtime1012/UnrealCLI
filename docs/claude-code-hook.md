# The Claude Code prompt hook

`ucli hook` is a `UserPromptSubmit` hook for Claude Code. It runs the decision engine and the
knowledge graph on each prompt before the model sees it, and adds the resulting pack as
context. The model starts its first turn with candidate tools already in hand. When the pack
holds what the task needs, no discovery turn is needed; when it does not, the pack's last
line names the way out, cheapest first: a keyword search (`ucli route "<2-5 keywords>"`), then
`describe_tools` for one tool's schema, then `list_toolsets`, with the size of its reply.

The hook is silent unless something ties the prompt to the Unreal editor: a project asset or
content path, a situation in the editor ("the mesh I have open"), or an Unreal word. "Run the
tests" and "git commit" get nothing. `ucli route --as-hook "<prompt>"` shows what the hook
would do with a prompt and why, and `ucli demo` shows what it adds on an invented catalog.

## Set up

```
pipx install git+https://github.com/Hengtime1012/UnrealCLI
ucli setup --project path/to/Game.uproject --dry-run   # see every change first
ucli setup --project path/to/Game.uproject
ucli index --project path/to/Game.uproject             # a headless editor run; close the editor first
ucli doctor --project path/to/Game.uproject
```

`ucli setup` registers the hook in the project's `.claude/settings.local.json`, next to the
gateway in `.mcp.json`, the plugin in the `.uproject` and the route instruction in
`Config/DefaultGame.ini` ([clients.md](clients.md) lists every change and how
`ucli uninstall` undoes it). The hook is written in exec form: the absolute path of the Python
that ran setup, then `-P -m ucli hook` (`-P` keeps files in the project folder off Python's
import path), plus `--db <path>` only when you gave setup a `--db` of
your own. It does not depend on `PATH`, and it stays out of sessions started outside the
project folder. `--no-hook` leaves it out; `--guard` also adds the `call_tool` guard described
in [clients.md](clients.md).

`ucli index` writes the index to `<Project>/Saved/UnrealCLI/graph.db` (or to `UCLI_DB`, if
set). Rebuild it when you enable plugins or add many assets. It refuses to run while an editor
has the project open, because both would write `Saved/`; close the editor, or pass `--force`.

`ucli doctor` checks the pieces the hook needs, in order: Python, the plugin files, the
project, its engine, the index the hook would read from this folder (with its age), the hook
entry in the project's or your user settings, a running editor, and the route instruction.
It prints one line of fix for anything missing and changes nothing.

## What it does, and what it refuses to do

- It only **adds** context. It never blocks, rewrites or answers a prompt. Whatever happens (an
  argument it does not know, a broken install, an event it cannot read), `ucli hook` exits 0
  and prints nothing but its JSON.
- It stays **silent** unless something ties the prompt to the editor, and silent when its best
  tools would be a guess. Slash commands, small talk and prompts it cannot classify get
  nothing. Conceptual questions are meant to get nothing too; the rules that recognize them
  miss some (the benchmark page says how often a request that needs no tool still got a pack).
- It **addresses** what the prompt names. Assets come with their object paths. Actors come
  with their object path, class, components and the assets they use, when the index recorded
  the level they are in: the headless export records the actors of the level it opened, with
  their labels. Classes written in words ("point light") come with their class path. The hook
  cannot ask the editor, so all of it is from the index, and actor lines say when the index
  was built.
- Within a session it does **not repeat itself**. The call instructions and the notation legend
  go with the first pack only; later packs open with one line that labels them as catalog
  data. When every tool a pack would show was sent earlier in the session, it adds just what
  is new for that prompt (the object path of an asset named for the first time, or a note
  that the request looks destructive) with the best-matching tool, and it stays silent when
  nothing is new. A pack with even one new tool is sent whole, earlier signatures included.
  Answers from the project index are added each time, within the same limits.
- It shows an **example call** only when one tool clearly leads, never for a tool that deletes
  or executes, never for a change when the request only reads, and never filled in with an
  asset the request copies or renames. Tools that remove something are tagged
  `[write, deletes]`, and a request that removes or overwrites something gets a one-line
  caution. When a pack offers several steps, one line says they can run in one call of the
  engine's `execute_python` tool.
- It adds at most `SESSION_CHAR_CAP` characters to one session (`ucli/hook.py`): a pack that
  would take the session past that is not sent.
- A pack is capped at `HOOK_MAX_CHARS` characters (`ucli/pack.py`), under the limit past which
  Claude Code saves hook context to a file and gives the model only the file's path and a
  short preview. A pack over the hook's own cap loses its lowest-ranked tools until it fits,
  and one that cannot fit is not sent, so what arrives is always a whole pack.
- For questions about the project ("what uses T_Rock_D?", "what would break if I delete
  BP_Door?") it adds the answer from the project index, with the time the index was built and
  the live call that checks it. The model still writes the reply, and the editor is still the
  authority.
- Any error makes it silent. `UCLI_HOOK=off` disables it.

## Which index it reads

The hook reads `UCLI_DB` if it is set, else `<Project>/Saved/UnrealCLI/graph.db` of the
project the session's folder is in. When that file is missing, it reads the index the UnrealCLI
editor plugin keeps beside it, `editor_graph.db`. That index holds no references between
assets, so questions such as "what uses T_Rock_D?" get no answer from it; the pack offers the
tools that find out instead. A hook given `--db` (by hand, or because you passed `--db` to
`ucli setup`) reads only that file, with no fallback.

## Options and state

| | |
|---|---|
| `ucli hook --db <path>` | The graph to read. |
| `UCLI_DB` | The graph to read when `--db` is not given. |
| `UCLI_HOOK=off` | Silences the hook (`0` and `false` work too). |
| `UCLI_HOOK_LOG=<file>` | Appends one line per prompt to the file: why the hook stayed silent (no index, and where it looked; the router abstained, and on what grounds; nothing new; a cap) or what it sent (characters, tools, which index). Sizes and outcomes only, never the prompt. |

The prompt arrives as UTF-8 and is read as UTF-8 whatever the console code page, so curly
quotes and non-ASCII names come through intact.

What the hook has added in a session (tool names, the assets it named, a character count,
whether the legend was sent) is kept in one small file per session: under `%TEMP%\ucli_hook`
on Windows, and under `$XDG_CACHE_HOME/ucli/hook` (default `~/.cache/ucli/hook`) elsewhere,
in a folder that only your account can read. Files older than three days are removed. If the
file cannot be written, the hook still adds its context; it just cannot tell what it sent
before.

## Limits worth knowing

- The hook cannot choose the model. The decision engine's tier suggestion is not used here.
- The index is a snapshot. Assets created since the last `ucli index` are unknown to it, and
  the actors it knows are those of the level open when it was built. A pack says "not in the
  index" for names it cannot resolve (the first few, when a prompt names many).
- It routes each prompt on its own. A follow-up such as "now make it red" names no topic, so
  the hook stays silent and the model works from what is already in the conversation.
- It cannot tell when Claude Code compacts or clears a conversation: its record of what it sent
  is kept per session id. After `/compact`, signatures and the notation legend it sent earlier
  may have been summarized away, and it may not send them again in that session. Name the tool
  you want, or start a new session.
- When it says nothing and you expected a pack, set `UCLI_HOOK_LOG` and look at the line for
  that prompt, or run `ucli route --as-hook "<prompt>"`.
- Pack text includes tool descriptions from the engine and from any plugin that registers
  toolsets. It is labeled as catalog data, and asset names are printed only when they look like
  identifiers, but treat third-party toolsets with the same care as any other input an agent
  reads.

The end-to-end pilot measures the hook's pack: in its "prompt hook" setup, the pack the hook
would add is appended to the request ([benchmarks.md](benchmarks.md#end-to-end)). The hook
itself was not run inside Claude Code for those measurements.

## By hand

Without `ucli setup`, add the hook to the project's `.claude/settings.json` (shared with the
project) or `.claude/settings.local.json` (yours only):

```json
{
  "hooks": {
    "UserPromptSubmit": [
      { "hooks": [ { "type": "command", "command": "ucli hook" } ] }
    ]
  }
}
```

This form needs the `ucli` command on the hook shell's `PATH`, which `pipx install` and
`uv tool install` arrange. To read a graph kept somewhere else, use
`"command": "ucli hook --db C:/path/to/graph.db"` or set `UCLI_DB`. Putting the hook in the
project's settings, not your user settings, keeps it out of sessions that have nothing to do
with Unreal. Connect Claude Code to the editor itself through the gateway (`ucli mcp`, see
[clients.md](clients.md)) or with the `.mcp.json` entry the editor's Model Context Protocol
settings generate.
