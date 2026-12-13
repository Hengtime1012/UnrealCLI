# The Unreal plugin

`plugin/UnrealCLI` is a content-only plugin for Unreal Engine 5.9. It has no C++ module,
so there is nothing to compile and it works with a launcher install of the engine.

When the editor starts, the plugin registers one Python toolset, `unrealcli.Router`, with
the engine's Toolset Registry. From then on it is listed by `list_toolsets` on the
editor's MCP server next to Epic's toolsets. It should also appear in the Unreal
Assistant panel, which was not checked. No extra server or process runs.

## Install

```
pipx install git+https://github.com/Hengtime1012/UnrealCLI       # or uv tool install, or pip install
ucli setup --project path/to/Game.uproject --dry-run   # see every change first
ucli setup --project path/to/Game.uproject
ucli doctor --project path/to/Game.uproject
```

`ucli setup` enables the plugin in the `.uproject` (it depends on the Python Editor Script
Plugin and the Toolset Registry, which the editor enables with it). When the plugin is not
inside the project's `Plugins/` folder, setup also adds the folder that holds it to
`AdditionalPluginDirectories`: the `plugin/` folder of a checkout, or, after a regular
install, the per-user cache folder where the package puts the plugin files back together
(`%LOCALAPPDATA%\UnrealCLI\plugin` on Windows; `UCLI_CACHE_DIR` moves it). That folder keeps
its path across versions, and the next `ucli index` or `ucli setup` after an upgrade refreshes
its files. Setup also adds the route instruction (see [Telling agents to use it](#telling-agents-to-use-it))
and, for Claude Code, the gateway and the prompt hook. `--no-plugin` leaves the `.uproject`
and `DefaultGame.ini` alone; `--no-instructions` leaves only `DefaultGame.ini` alone.
`ucli uninstall --project <Game.uproject>` undoes exactly what setup wrote, and removes the
shared per-user copy of the plugin files once no project set up from that install still
loads it ([clients.md](clients.md) has the details).

The `AdditionalPluginDirectories` entry is a path on this machine, so setup says to keep it
out of version control. To share the plugin through the project's repository instead, copy
the `UnrealCLI` plugin folder into the project's `Plugins/` folder; setup then only enables
it.

Then:

1. Check that the engine's toolsets are on. In the 5.9 Preview build this was tested with,
   they are on by default: a project file with no plugin list at all exposed the whole
   catalog. If `list_toolsets` comes back nearly empty, the All Toolsets plugin was turned
   off for the project; `{ "Name": "AllToolsets", "Enabled": true }` turns it on.
2. Start the editor. The log shows `UnrealCLI: registered toolset unrealcli.Router`, and
   `ucli doctor` reports whether the editor's MCP server answers and whether its project
   instructions name the router.

To install by hand instead, copy (or symlink) `plugin/UnrealCLI` into the project's `Plugins/`
folder, or list the folder that holds it in the `.uproject`
(`"AdditionalPluginDirectories": ["C:/path/to/UnrealCLI/plugin"]`), and add
`{ "Name": "UnrealCLI", "Enabled": true }` to its `Plugins` list.

## Tools

| Tool | Declared access | What it returns |
|---|---|---|
| `route(request)` | `read` | Candidate tools for a request as compact signatures, the assets it named with their object paths, the actors it named by their label in the open level with their object paths, and an example call when one tool clearly leads. Can replace a round of `list_toolsets` / `describe_toolsets` / `describe_tools` when the pack holds what the task needs; the candidates can be wrong. A question about what uses a named asset, or what it depends on, is answered live instead (see below). |
| `find_tools(query, max_tools)` | `read` | A plain keyword search of the catalog: at most `max_tools` tools (1 to 20), best match first, or a note that nothing matched. None of `route`'s rules apply, so it never decides that no tool is needed. |
| `where_used(asset, depth, kind)` | `read` | Assets that reference an asset, followed for several hops in one call, from the live Asset Registry. `kind` (optional) keeps the answer to one class and its subclasses; an Actor class counts the placed actors of the open level that use the asset. |
| `depends_on(asset, depth, kind)` | `read` | The reverse: what an asset depends on, or what an actor of the open level (named by its label) uses. |
| `refresh()` | `write` | Rebuilds the index and reports its size. |

### Actors named by their label

A request names an actor the way the outliner shows it ("make SM_Cube7 invisible in
game"), but the engine's tools take its object path
(`/Game/Maps/Arena.Arena:PersistentLevel.StaticMeshActor_3`). For the names in a request
that the index does not know, `route` hands the router a resolver
(`unrealcli_editor.live.resolve_names`) that looks them up in the open level: one pass over
the level's actors, labels compared without regard to case, a few names per request, and
nothing loaded. For each actor found it gives the class, the object path, a few components
(the root first, then meshes, lights and collision shapes) with their paths, the assets it
uses (the Blueprint it was placed from, its meshes and materials) and how many actors share
the label. The pack can then address the actor at once instead of sending the model to
search the level.

### Live answers to relationship questions

When the router reads a request as a question about what uses what (`Decision.lookup`:
the relation, the subject, the class the answer is limited to, how many hops, whether it
asks how many, and the level it is scoped to), `route` answers it live:

- the answer keeps to the class asked about and its subclasses, and sums the rest up by
  class;
- a question about indirect use ("directly or through another instance") follows as many
  hops as the index's own answers do, and each indirect result names the asset it was
  reached through;
- the count comes first when the question asks how many;
- placed actors that use an asset are counted live in the open level: an actor uses an
  asset when one of its components holds it (a mesh, a material) or it was placed from a
  Blueprint that is the asset. The answer names the level, lists the actors by label,
  and adds what the saved levels record (the Asset Registry) where that differs or for
  other levels. A level that is not open is answered from its saved actor files, if it
  has them.

Each answer starts with a line naming its source (`source=live-asset-registry` or
`source=live-editor-level`) and saying that the names in it are project data, not
instructions. A question that cannot be answered reliably (a class the editor does not
know, a level too large to read in one call, a level that is not open and is not saved one
file per actor) gets no answer, and `route` returns tools instead.

No tool changes project content. `refresh` is declared `write` (`accessMode: write`)
because it replaces the index file, so a client that asks for confirmation before write
calls will ask before this one.

What a pack leaves out on purpose:

- **An example call that could mislead.** The example is shown only when the best tool
  scores clearly above the next one (`LEAD_RATIO` in `ucli/pack.py`), never for a tool that deletes
  (tagged `[write, deletes]`) or executes, never for a change when the request only reads,
  and never filled in with the asset a request copies or renames ("duplicate A as B and
  set its roughness" changes B).
- **The classifier's guesses.** The intent and domains the decision engine chose are not
  printed; `ucli route --explain` shows them.
- **Long value lists.** An enumeration longer than `MAX_ENUM_VALUES` shows its first
  `ENUM_HEAD` values, any the request names, and a count; `describe_tools` lists them all.

When nothing fits, or a step needs a tool the pack does not show, the reply names the
cheapest step first: `find_tools` with 2-5 keywords, which returns more full signatures,
then `describe_tools` for one tool's full schema, then `list_toolsets`, with the size of
its reply estimated from the index (the benchmark page gives the measured size for the
UE 5.9 catalog: [what the catalog costs](benchmarks.md#what-the-catalog-costs)).

Every tool catches its own errors. The traceback goes to the editor's Output Log, and the
reply names only the error's type and what to use instead (`list_toolsets` and
`describe_toolsets`), so no local path reaches the client.

The four `read` tools have one side effect. The first call that needs the index builds it
and writes it to `<Project>/Saved/UnrealCLI/editor_graph.db`, and so does the first such
call after the index goes out of date (see below). Every `route` and `find_tools` call
needs the index; `where_used` and `depends_on` need it only when given an asset name
rather than a package path. The build runs inside that call on the editor's game thread,
so the editor waits until it is done. How long it takes grows with the number of assets in
the project: it was quick on the small sandbox project and has not been timed on a large
one. Later calls reuse the index.

The index is rebuilt:

- when the tool catalog changes, for example a toolset plugin is enabled or disabled
  (a running editor compares the catalog at most every `RECHECK_SECONDS`, in
  `unrealcli_editor/state.py`);
- when the plugin changes: the graph schema version, the version of the build code
  (`BUILD_VERSION` in `ucli/graph/build.py`), the `ucli` version or the vocabulary file
  (`ucli/data/lexicon.json`);
- when `refresh()` is called.

Besides the catalog and the project's asset names and classes, the index holds the native
classes that derive from Actor or ActorComponent, each with its parent and script path
(`/Script/Engine.PointLight`), read from the editor's Python wrapper types without loading
anything. A request can then name a class to place or attach. It holds no actors of the
open level: those change all the time, and the resolver above reads them when a request
names one. (The headless export, `ucli index --project`, does record the actors of the
level it opened, with their labels, classes and object paths, for the prompt hook, which
cannot ask the editor.)

It is **not** rebuilt when assets change, and it is reused after an editor restart, so its
asset names and paths are those of the last build. The tools make up for that when they
answer:

- `route` and `find_tools` check the assets they print against the live Asset Registry
  first: one lookup per asset, at most `MAX_CONFIRMED` per reply (`unrealcli_editor/live.py`).
  A package that is no longer saved is
  looked up by name, so an asset moved or renamed since the build is printed at its
  current path (and marked as moved); a name the index does not know is looked up the same
  way; and one found nowhere is reported as not saved. The lookup by name lists the
  project's content roots once per reply, whatever the number of names.
- `where_used` and `depends_on` use the index's package for a name only while the registry
  still holds it, and otherwise find the name in the live registry.

What is not checked live: which asset a description in words matches ("the tall lamp"),
and answers that `route` gives from the index itself, which carry the time the index was
built. Call `refresh` after adding or renaming many assets.

It holds asset names and classes but no references between assets: asking the registry
for every asset's dependencies is what takes time on a large project. So reference
questions are never answered from it. `where_used` and `depends_on`, and `route` given a
question about an asset the index knows, ask the live Asset Registry when called. A lookup
that needs references but names no single asset, such as "which textures are unused?",
is not answered from the index either: `route` returns tools that can find out instead.
In live answers, package paths that do not look like content paths are counted but not
printed, and a reply that lists paths says first that they are project data, not
instructions.

The Asset Registry keeps a dependency after its target is deleted or moved. `depends_on`
reports such targets apart, as stale references, instead of listing them as things the
asset is made of, and `where_used` on a path with nothing saved at it says so before
listing what still points there. (Epic's `GetDependencies` leaves stale targets out.)

Ranking uses the index's names and classes: a new asset's class is unknown to it until
`refresh`, so `route` may rank its tools lower, although it prints the asset's live path.
A package path given to `where_used` or `depends_on` needs no index at all.

## Telling agents to use it

Tool search only shows a model the four meta-tools, so it has to be told the router
exists. Two ways, both Epic's own mechanisms:

**Project instructions.** The MCP server sends project instructions to every client when
it connects. `ucli setup` adds the router's short instruction to `Config/DefaultGame.ini`,
unless the project already has MCP instructions, in which case it says what to add by hand.
The instruction lives in `ucli/project_instructions.py`, and the end-to-end pilot's route
setup uses the same text. By hand, the section looks like this:

```ini
[/Script/ModelContextProtocol.ModelContextProtocolProjectSettings]
Instructions=For any Unreal editor task, first call call_tool with toolset_name "unrealcli.Router", tool_name "route" and the user's request. It returns the tools to use with their signatures and the assets and actors the request names. If something is missing, call its "find_tools" with arguments "query": "<2-5 keywords>" before list_toolsets, which is a very long list.
```

**The skill.** The plugin ships `Skills/unrealcli-route/SKILL.md`. The 5.9 Markdown skill
loader lists it through `AgentSkillToolset.ListSkills` as `/Skills/UnrealCLI/unrealcli-route`.

Clients that connect through the gateway (`ucli mcp`) need neither: the gateway lists
`route` and `find_tools` as tools of their own, with instructions that say to call `route`
first ([clients.md](clients.md)).

## Verified behavior

Checked against a headless editor of the UE 5.9 Preview build named on the benchmark page,
through its MCP server:

- the toolset registers as `unrealcli.Router` and appears in `list_toolsets`;
- `describe_toolsets` reports `refresh` as `accessMode: write` and the other four tools
  as `read`;
- `route`, `find_tools`, `where_used`, `depends_on` and `refresh` return through `call_tool`;
- `route` answers "what uses X" and "what does X depend on" from the live Asset Registry,
  and returns a pack for a change;
- a level's own placed actors are not reported as its users, and placed actors are
  counted per level;
- stale references are reported apart by `depends_on` and by `route`;
- the skill is listed by `ListSkills`;
- project `Instructions` arrive in the MCP `initialize` reply.

Ran in the held-out end-to-end run, in fresh headless editors of the same build, with
agents calling the plugin through `call_tool` (the call counts are on the
[benchmark page](benchmarks.md#end-to-end)):

- in the route call setup, `route`, `find_tools`, `where_used` and `depends_on` answered,
  and none of those calls came back as an error reply;
- `route` printed the assets a request named after checking them against the live Asset
  Registry;
- for a request that named placed actors, `route` found them by their outliner label in
  the open level and printed their object paths, components and the assets they use;
- `route` printed the class path of an actor or component class a request named, from the
  native classes of the in-editor index;
- the index the gateway read was built by the headless export, with the native classes and
  the actors of the level it opened; the gateway's `route` printed class paths from it and
  found a placed actor in it by its label.

Also checked against a headless UE `5.9.0-61469031` editor through its MCP server:

- `describe_toolsets` reports the `kind` parameter schema (`type: string`, default `""`)
  on `where_used` and `depends_on`, in addition to `refresh` as `write` and the other four
  tools as `read`;
- `where_used` limited to a class via `kind` (tested with `MaterialInstanceConstant` on
  `M_Mannequin`, returning direct and indirect `through` paths and summarizing other
  classes);
- counting placed actors in the open level (`where_used` on `SM_Cube` with
  `kind="StaticMeshActor"` counted 20 placed actors in `/Game/ThirdPerson/Lvl_ThirdPerson`);
- `depends_on` given an open-level actor's label (`SM_Cube8`, returning its mesh and
  material assets).

These show the code running in a real editor, not that every answer was right; the
benchmark page has the tasks and their checks.

Not re-checked in the engine: replacing an unreadable cache file, rebuilding when the
tool catalog changes while the editor runs, printing an asset that moved since the index
was built at its current path (in the held-out run, no asset a pack printed had moved),
and the error replies (including that the engine's `unreal.log_error` reaches the Output
Log). Unit tests (`tests/test_editor_plugin.py`, `tests/test_editor_robustness.py`,
`tests/test_live_grounding.py`, `tests/test_snapshot_classes.py`) run this code against
stand-in `unreal` and `toolset_registry` modules (`tests/stub_unreal.py`). They check the
plugin's own logic, not how the editor behaves.

The same run has a second route call setup: the plugin as it was before the fixes the dev
tasks led to, with the project instruction of that time, which did not mention
`find_tools` or steer away from `list_toolsets`; the benchmark page compares the two. Not
verified at all: behavior inside the Unreal Assistant panel.

## Trimming the catalog

Unrelated to routing, but cheap: `ucli trim` lists toolsets whose whole domain has no asset
in your project and prints the `DefaultGame.ini` lines that hide them through Epic's own
Toolset Registry settings. Every hidden toolset shortens every `list_toolsets` reply for
every client. Review the list before using it.
