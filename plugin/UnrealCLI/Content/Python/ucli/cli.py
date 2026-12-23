"""Command line for UnrealCLI.

  ucli demo                               the pipeline on an invented catalog (no engine needed)
  ucli doctor                             check the setup, with a fix for each problem
  ucli index --project Game.uproject      build the knowledge graph (headless editor run)
  ucli index --mcp                        ... or from a running editor (tool catalog only)
  ucli route "tint MI_Rock red"           decision + context pack for a request
  ucli graph refs BP_Door --depth 3       ask the project graph directly
  ucli vectors search "see-through mesh"  match tools by meaning (optional extra; see docs/vector-search.md)
  ucli map                                a static name-only tool map (for CLAUDE.md or a skill)
  ucli trim                               suggest toolsets this project could hide
  ucli hook                               Claude Code UserPromptSubmit hook (reads stdin)
  ucli call Toolset.Tool '{"a": 1}'       call one editor tool by hand
  ucli py script.py                       run Python in a running editor
  ucli bench ...                          routing quality and modeled cost (see docs/benchmarks.md)

Run it with any Python 3.11+, including the one inside the engine:
``<Engine>/Engine/Binaries/ThirdParty/Python3/Win64/python.exe -m ucli ...``

Only the standard library is imported at the top of this file. The rest of the package
is imported by the command that needs it, so a broken or half-updated install cannot stop
``ucli hook`` from exiting quietly.

A failure the user can act on (a missing file, an unreadable graph, an editor that does
not answer) ends in a short message and exit code 1, not a traceback; ``UCLI_DEBUG=1``
shows the traceback.
"""

from __future__ import annotations

import argparse
import contextlib
import json
import os
import shutil
import sys
import textwrap
from typing import TYPE_CHECKING, Any

from . import __version__

if TYPE_CHECKING:
    from .graph import Graph
    from .lexicon import Lexicon

# The engine's Python scripting toolset and tool, as ``ucli py`` calls them.
PYTHON_TOOLSET = "editor_toolset.toolsets.python_scripting.PythonScriptingTools"
PYTHON_TOOL = "execute_python"
REBUILD = "rebuild it with ucli index --project <Game.uproject> (or --mcp, or --snapshot)"

# How `ucli --help` groups the commands. A command in none of these (one another module
# adds) is listed under "More commands".
START_COMMANDS = ("demo", "setup", "doctor")
EVERYDAY_COMMANDS = ("index", "route", "graph", "vectors", "map", "trim", "hook", "call", "py", "sandbox")
MAINTAINER_COMMANDS = ("bench", "cards", "legacy-coverage")


def _debug() -> bool:
    """``UCLI_DEBUG=1``: let errors through with their tracebacks."""
    return os.environ.get("UCLI_DEBUG", "").strip().lower() not in ("", "0", "false", "no", "off")


def positive_int(text: str) -> int:
    """An argparse type: a whole number of 1 or more."""
    try:
        value = int(text)
    except ValueError:
        raise argparse.ArgumentTypeError(f"{text!r} is not a whole number") from None
    if value < 1:
        raise argparse.ArgumentTypeError(f"must be 1 or more, not {value}")
    return value


def _open_graph(args: argparse.Namespace) -> "Graph":
    """The graph a command reads, checked: one this version of ucli understands."""
    import sqlite3

    from .graph import Graph
    from .graph.store import SCHEMA_VERSION
    from .paths import existing_db_path

    path = existing_db_path(getattr(args, "db", None))
    graph = Graph(path, readonly=True)
    try:
        found = graph.get_meta("schema_version")
    except sqlite3.DatabaseError as error:
        graph.close()
        raise SystemExit(f"{path} is not an UnrealCLI knowledge graph ({error}): {REBUILD}") from None
    if str(found) != str(SCHEMA_VERSION):
        graph.close()
        raise SystemExit(f"the knowledge graph at {path} has schema version {found}, and ucli {__version__} reads version {SCHEMA_VERSION}: {REBUILD}")
    return graph


# -- index -------------------------------------------------------------------------------


def _check_writable(db_path: str) -> None:
    """Fail now, not after a long export, when the graph cannot be written where it would go."""
    if os.path.isdir(db_path):
        raise SystemExit(f"{db_path} is a folder: --db takes the path of the graph file to write")
    probe = os.path.dirname(os.path.abspath(db_path))
    while not os.path.exists(probe):
        parent = os.path.dirname(probe)
        if parent == probe:
            break
        probe = parent
    if not os.path.isdir(probe) or not os.access(probe, os.W_OK):
        raise SystemExit(f"cannot write the graph to {db_path}: {probe} is not a writable folder. Pass --db <a path you can write>.")


def _editor_for_index(args: argparse.Namespace, project: str | None) -> str:
    """The editor to read a catalog from, checked before anything waits on it.

    ``--mcp URL``, else ``UCLI_MCP_URL``, else the editor that has the project (``--project``
    or the one around the current folder) open. Another project's editor would hand over
    different toolsets, since projects enable different plugins. When no editor is known
    and nothing answers at the default address, this fails at once; when the address was
    given or an editor registered it, a silent port gets a note, then the usual wait.
    """
    from .doctor import port_open
    from .mcp.client import McpError, check_url
    from .paths import find_project_file
    from .ue.engine import EditorNotRunning, default_mcp_url, running_mcp_urls

    if args.mcp:
        url, known = args.mcp, True
    elif os.environ.get("UCLI_MCP_URL"):
        url, known = os.environ["UCLI_MCP_URL"], True
    else:
        project = project or find_project_file()
        try:
            url = default_mcp_url(project)
        except EditorNotRunning as error:
            raise SystemExit(str(error)) from None
        known = bool(running_mcp_urls(project or None))
    try:
        parts = check_url(url, args.allow_remote)
    except McpError as error:
        raise SystemExit(str(error)) from None
    if port_open(parts.hostname or "127.0.0.1", parts.port or (443 if parts.scheme == "https" else 80)):
        print(f"reading the tool catalog from {url} (an editor that is still starting can take a minute) ...", file=sys.stderr)
        return url
    if not known:
        raise SystemExit(
            f"no running Unreal editor was found: none has registered itself, and nothing answers at {url}.\n"
            "Open the project in Unreal Editor 5.9 or newer (its MCP server starts with the editor) and run this again, "
            "or pass the server's address: ucli index --mcp http://127.0.0.1:<port>/mcp"
        )
    print(f"nothing answers at {url} yet; waiting up to 2 minutes for the editor (Ctrl+C stops) ...", file=sys.stderr)
    return url


NO_TOOLSETS = (
    "no toolsets came back, so there is nothing to route to. Check that the project runs on Unreal Engine 5.9 or "
    "newer with the Toolset Registry and All Toolsets plugins on (the 5.9 default; a .uproject that turns AllToolsets "
    "off hides the catalog). ucli doctor checks the rest."
)


def cmd_index(args: argparse.Namespace) -> int:
    from . import snapshot as snapshots
    from .graph.build import build_database
    from .mcp.client import McpError
    from .paths import ProjectNotFound, default_db_path, find_project_file, prepare_graph_folder, project_argument

    try:
        project = project_argument(args.project) if args.project else None
    except ProjectNotFound as error:
        raise SystemExit(str(error)) from None
    snapshot_path = None  # a headless export's snapshot: kept until the graph is built from it
    if args.snapshot:
        if not os.path.isfile(args.snapshot):
            raise SystemExit(f"no such snapshot file: {os.path.abspath(args.snapshot)}")
        db_path = default_db_path(args.db, start=os.path.dirname(project) if project else None)
        _check_writable(db_path)
        try:
            data = snapshots.load(args.snapshot)
        except (OSError, ValueError) as error:
            raise SystemExit(f"cannot read the snapshot {args.snapshot}: {error}") from None
    elif args.mcp is not None:
        # The project's own graph when one is named or found, as for every command.
        db_path = default_db_path(args.db, start=os.path.dirname(project) if project else None)
        _check_writable(db_path)
        url = _editor_for_index(args, project)
        try:
            data = snapshots.from_mcp(url, allow_remote=args.allow_remote)
        except McpError as error:
            raise SystemExit(f"{error}\n(ucli doctor checks the connection to the editor)") from None
    else:
        project = project or find_project_file()
        if not project:
            raise SystemExit(
                "give --project <Game.uproject>, --mcp [url] or --snapshot <file> (there is no .uproject in or above this folder).\n"
                "To see UnrealCLI work without a project or an engine: ucli demo"
            )
        snapshot_path = _export_headless(args, project)
        data = snapshots.load(snapshot_path)
        # The project's own graph unless --db or UCLI_DB says otherwise, as for every command.
        db_path = default_db_path(args.db, start=os.path.dirname(project))
    listed = len(data.get("toolsets") or [])
    if args.exclude:
        data["toolsets"] = [entry for entry in data.get("toolsets") or [] if not str(entry.get("name", "")).startswith(tuple(args.exclude))]
    if not data.get("toolsets"):
        if snapshot_path and not args.keep_snapshot:
            os.remove(snapshot_path)
        if listed:
            raise SystemExit(f"--exclude left out all {listed} toolsets: there is nothing to index")
        raise SystemExit(NO_TOOLSETS)
    try:
        prepare_graph_folder(db_path)
        stats = build_database(data, db_path)
    except OSError as error:
        # The export took a minute or more: keep its snapshot so a retry needs no editor.
        retry = f'\nThe snapshot is kept; once that is fixed: ucli index --snapshot "{snapshot_path}" --db "{db_path}"' if snapshot_path else ""
        raise SystemExit(f"{error}{retry}") from None
    if snapshot_path and not args.keep_snapshot:
        os.remove(snapshot_path)
    catalog, assets = stats["catalog"], stats["assets"]
    print(f"knowledge graph: {db_path}")

    def count(number: Any, noun: str) -> str:
        return f"{number} {noun}{'' if number == 1 else 's'}"

    print(
        f"  {count(catalog['toolsets'], 'toolset')}, {count(catalog['tools'], 'tool')} ({count(catalog['clones'], 'clone')}), "
        f"{count(assets['assets'], 'asset')}, {count(assets['actors'], 'level actor')}, {count(stats['skills'], 'skill')}"
    )
    print(f"  edges: {json.dumps(stats['graph']['edges'], sort_keys=True)}")
    stale = int(assets.get("stale_targets") or 0)
    if stale:
        print(f"  {stale} package{' is' if stale == 1 else 's are'} still referenced but not saved in the project (stale references: deleted or moved assets)")
    if not catalog["tools"]:
        raise SystemExit(NO_TOOLSETS)
    print('next: ucli route --explain "<a request>" shows a pack; ucli doctor checks the hook and the editor')
    return 0


def _export_headless(args: argparse.Namespace, project: str) -> str:
    """Check everything a headless export needs, announce it, run it and return the snapshot path."""
    from .doctor import MIN_ENGINE, engine_version
    from .paths import PluginNotFound, default_db_path, plugin_dir
    from .ue.engine import EngineNotFound, editor_cmd, find_engine_root, instances_of
    from .ue.headless import HeadlessRunError, SettingsRestoreError, export_snapshot

    try:
        plugin_dir(args.plugin_dir)  # the editor runs the plugin's Python: no plugin, no export
    except PluginNotFound as error:
        raise SystemExit(str(error)) from None
    if args.engine and not os.path.isfile(editor_cmd(args.engine)):
        raise SystemExit(
            f"{os.path.abspath(args.engine)} is not an Unreal Engine folder (no {editor_cmd(args.engine)}): "
            "--engine takes the engine's root, the folder that holds Engine/"
        )
    _check_writable(default_db_path(args.db, start=os.path.dirname(project)))
    if not args.force:
        running = instances_of(project)
        if running:
            raise SystemExit(
                f"an editor already has {project} open ({running[0]['url'] or 'no MCP address recorded'}). Close it, pass --force to "
                "export next to it anyway, or read its catalog instead: ucli index --mcp"
            )
    try:
        engine_root = find_engine_root(project, args.engine)
    except EngineNotFound:
        engine_root = None  # the export reports this itself, before it starts anything
    if engine_root:
        version = engine_version(engine_root)
        if version and tuple(version["version"][:2]) < MIN_ENGINE:
            raise SystemExit(
                f"{engine_root} is Unreal Engine {version['text']}; UnrealCLI needs 5.9 or newer (its MCP server and "
                "Toolset Registry). Pass --engine <the root of a 5.9 engine>."
            )
        which = f"Unreal Engine {version['text']}" if version else engine_root
        print(f"starting a headless editor ({which}) on {project}: no window, usually 15-90 s ...", file=sys.stderr)
    try:
        return export_snapshot(
            project,
            engine_root=engine_root or args.engine,
            include_assets=not args.no_assets,
            timeout=args.timeout,
            plugin=args.plugin_dir,
            force=args.force,
        )
    except SettingsRestoreError as error:
        print(f"warning: {error}", file=sys.stderr)  # the export itself worked
        if not error.snapshot_path:
            raise SystemExit(str(error)) from None
        return error.snapshot_path
    except EngineNotFound as error:
        raise SystemExit(f"{error}\n(ucli doctor shows which engine the project asks for)") from None
    except HeadlessRunError as error:
        raise SystemExit(str(error)) from None


# -- route, graph, map, trim -----------------------------------------------------------------


def cmd_route(args: argparse.Namespace) -> int:
    from .router import Router
    from .tokens import make_counter

    with _open_graph(args) as graph, contextlib.ExitStack() as opened:
        counter = make_counter(args.tokenizer)
        if args.vectors:
            from .vectors import open_router

            router: Router = opened.enter_context(open_router(graph, counter))
        else:
            router = Router(graph, counter=counter)
        router.schema_mode = "json" if args.json_schemas else "signature"
        request = " ".join(args.request)
        # Asking the router by hand is asking about Unreal. --as-hook shows what the prompt
        # hook would do instead: it stays silent when nothing ties the prompt to the editor.
        result = router.route(request, k=args.k, token_budget=args.budget, assume_unreal=not args.as_hook)
    if args.json:
        payload = result.as_dict()
        payload["pack"] = result.pack
        print(json.dumps(payload, indent=1))
        return 0
    if args.explain:
        decision = result.decision
        print(f"# intent={decision.intent} confidence={decision.confidence} route={decision.route} tier={decision.tier} (experimental) k={decision.k}")
        for reason in decision.reasons:
            print(f"#   {reason}")
        for tool in result.tools:
            print(f"#   {tool.score:5.2f} {tool.role:9} {tool.name}  {'; '.join(tool.why)}")
        print(f"# pack: {len(result.pack)} chars, {result.pack_tokens} tokens ({router.counter.name}), retrieval confidence {result.retrieval_confidence}, {result.elapsed_ms:.1f} ms")
    if result.pack:
        print(result.pack)
    elif not args.explain:
        why = result.decision.reasons[-1] if result.decision.reasons else ""
        print(f"(nothing to add: no editor tool is needed, or nothing matched well enough. {why})".replace(". )", ".)"), file=sys.stderr)
    return 0


def cmd_vectors(args: argparse.Namespace) -> int:
    from . import vectors
    from .router import Router, RouterConfig

    request = " ".join(args.request)
    if args.what == "search" and not request:
        raise SystemExit('ucli vectors search needs some words, for example: ucli vectors search "make the mesh see-through"')
    if args.what == "build" and request:
        raise SystemExit("ucli vectors build takes no words: it embeds every tool of the graph")
    with _open_graph(args) as graph:
        path = vectors.default_index_path(graph.path)
        if args.what == "build":
            _check_writable(path)
            if not vectors.model_present():
                print(f"downloading the embedding model (83 MB, once) from {vectors.MODEL_URL}\n  to {vectors.model_dir()}", file=sys.stderr)
                vectors.download_model()
            with vectors.VectorIndex.build(graph, vectors.MiniLMEmbedder(), path) as index:
                print(f"embedded {index.meta['tools']:,} tools with {index.meta['model']} ({index.meta['dimensions']} dimensions) -> {path} ({os.path.getsize(path):,} bytes)")
            return 0
        with contextlib.ExitStack() as opened:
            if args.mode == "bm25":
                router = Router(graph, config=RouterConfig.lexical_only())
            else:
                router = opened.enter_context(vectors.open_router(graph, text_only=True, mode=args.mode))
            found = router.rank(router.engine.decide(request), limit=args.k)
    if args.json:
        print(json.dumps([{"name": tool.name, "score": round(tool.score, 4)} for tool in found], indent=1))
        return 0
    for tool in found:
        print(f"{tool.score:6.3f}  {tool.name}")
    return 0


def _find_asset(graph: "Graph", name: str):
    from .graph import query

    node = query.asset_node(graph, name)
    if node is None:
        matches = query.assets_named(graph, name)
        stale = query.stale_named(graph, name)
        if len(matches) > 1:
            raise SystemExit(f"{len(matches)} assets are named {name}: " + ", ".join(match.key for match in matches[:8]))
        if len(stale) > 1:
            # Nothing is saved under this name, but several paths with it are still referenced.
            raise SystemExit(f"no asset is named {name}; {len(stale)} stale references carry the name: " + ", ".join(match.key for match in stale[:8]))
        raise SystemExit(f"no asset named {name} in the index (ucli graph find {name} searches by words)")
    return node


def cmd_graph(args: argparse.Namespace) -> int:
    if args.what != "stats" and not args.name:
        thing = "an asset or class name" if args.what == "tools" else ("words to look for" if args.what == "find" else "an asset name")
        raise SystemExit(f"ucli graph {args.what} needs {thing}, for example: ucli graph {args.what} {'rock' if args.what == 'find' else 'T_Rock_D'}")
    with _open_graph(args) as graph:
        return _graph_query(graph, args)


def _graph_query(graph: "Graph", args: argparse.Namespace) -> int:
    from .graph import query

    as_json = bool(getattr(args, "json", False))
    if args.what == "stats":
        payload = graph.stats()
        payload["built"] = graph.get_meta("generated_at")
        payload["engine"] = graph.get_meta("engine_version")
        print(json.dumps(payload, indent=1))
        return 0
    if args.what in ("refs", "deps"):
        node = _find_asset(graph, args.name)
        found = (query.referencers if args.what == "refs" else query.dependencies)(graph, node, args.depth)
        relation = "referencers" if args.what == "refs" else "dependencies"

        def what(item: Any) -> str:
            return "nothing saved there: a stale reference" if query.is_stale(item) else str(item.data.get("class") or item.kind)

        also = []
        if args.what == "refs" and not args.name.startswith("/") and not query.is_stale(node):
            # A moved asset leaves references to its old path: "0 referencers" would hide them.
            also = [(old, query.referencers(graph, old, 1)) for old in query.stale_named(graph, args.name)]
        if as_json:
            payload = {
                "asset": node.key, "class": what(node), "relation": relation, "depth": args.depth,
                "found": [{"key": other.key, "hops": hops, "class": what(other)} for other, hops in found],
            }
            if also:
                payload["stale_paths_with_this_name"] = [
                    {"key": old.key, "referencers": [{"key": other.key, "hops": hops, "class": what(other)} for other, hops in holders]} for old, holders in also
                ]
            print(json.dumps(payload, indent=1))
            return 0
        print(f"{node.key} ({what(node)}): {len(found)} {relation} within {args.depth} hop(s)")
        for other, hops in found:
            print(f"  {hops}  {other.key}  ({what(other)})")
        for old, holders in also:
            print(f"also under this name: nothing is saved at {old.key}, which {len(holders)} package(s) still reference")
            for other, hops in holders:
                print(f"  {hops}  {other.key}  ({what(other)})")
        return 0
    if args.what == "tools":
        node = query.asset_node(graph, args.name)
        if node is not None:
            chain = [(name, 1.0 / (1 + depth)) for name, depth, how in query.asset_class_chain(graph, node) if how == "is"]
        else:
            chain = [(name, 1.0 / (1 + depth)) for name, depth in query.class_ancestors(graph, args.name)]
        tools = query.tools_for_classes(graph, chain, ("takes", "takes_class"))
        nodes = graph.nodes_by_ids(tools)
        ranked = sorted(tools.items(), key=lambda item: (-item[1][0], nodes[item[0]].key))
        if as_json:
            print(json.dumps([{"tool": nodes[tool_id].key, "weight": round(weight, 2), "takes": via} for tool_id, (weight, via) in ranked], indent=1))
            return 0
        for tool_id, (weight, via) in ranked:
            print(f"  {weight:4.2f}  {nodes[tool_id].key}  (takes {via})")
        return 0
    if args.what == "find":
        from .graph.build import SCOPE_ASSET
        from .text import terms

        hits = graph.search(SCOPE_ASSET, terms(args.name), limit=15)
        nodes = graph.nodes_by_ids(node_id for node_id, _ in hits)
        if as_json:
            print(json.dumps([{"asset": nodes[node_id].key, "score": round(score, 1), "class": nodes[node_id].data.get("class")} for node_id, score in hits], indent=1))
            return 0
        for node_id, score in hits:
            print(f"  {score:5.1f}  {nodes[node_id].key}  ({nodes[node_id].data.get('class')})")
        return 0
    raise SystemExit(f"unknown graph query {args.what}")


def tool_map_rows(graph: "Graph") -> list[dict[str, Any]]:
    """Every toolset with the sorted names of its tools."""
    rows = []
    for toolset in graph.nodes("toolset"):
        tool_ids = [target for _kind, target, _weight in graph.out_edges(toolset.id, ["has_tool"])]
        rows.append({"toolset": toolset.key, "tools": sorted(node.name for node in graph.nodes_by_ids(tool_ids).values())})
    return rows


def tool_map(graph: "Graph") -> str:
    """Every toolset with its tool names and nothing else: a static map a model can keep cached."""
    lines = ["Unreal editor tools by toolset (names only; get a schema with describe_tools, call with call_tool):"]
    for row in tool_map_rows(graph):
        lines.append(f"{row['toolset']}: {', '.join(row['tools'])}")
    return "\n".join(lines)


def cmd_map(args: argparse.Namespace) -> int:
    with _open_graph(args) as graph:
        text = json.dumps({"toolsets": tool_map_rows(graph)}, indent=1) if args.json else tool_map(graph)
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(text + "\n")
        print(f"wrote {args.out} ({len(text):,} characters)")
    else:
        print(text)
    return 0


def trim_suggestions(graph: "Graph", lexicon: "Lexicon") -> list[dict[str, Any]]:
    """Toolsets whose whole domain has no asset in this project: candidates to hide.

    Unreal's Toolset Registry settings accept block patterns; hiding toolsets a project
    never uses shrinks every ``list_toolsets`` reply for every client.
    """
    from .graph import query

    present = {str(node.data.get("class") or "") for node in graph.nodes("asset") if not node.data.get("external")}
    expanded = set(present)
    for class_name in present:
        expanded.update(name for name, _depth in query.class_ancestors(graph, class_name))
    suggestions = []
    for domain in lexicon.domains.values():
        if not domain.classes or not domain.toolsets:
            continue  # domains without asset classes (logs, settings, ...) are always relevant
        if expanded & set(domain.classes):
            continue
        toolsets = [node for node in graph.nodes("toolset") if domain.id in lexicon.domains_for_toolset(node.key)]
        # Only suggest toolsets that belong to this unused domain and to no used one.
        toolsets = [
            node for node in toolsets
            if all(not (expanded & set(lexicon.domains[other].classes)) for other in lexicon.domains_for_toolset(node.key) if lexicon.domains[other].classes)
        ]
        if toolsets:
            chars = sum(len(f"- {node.key}: {node.data.get('description') or ''}") + 1 for node in toolsets)
            suggestions.append({"domain": domain.id, "label": domain.label, "toolsets": [node.key for node in toolsets], "listing_chars": chars})
    return suggestions


TRIM_SECTION = "[/Script/ToolsetRegistry.ToolsetRegistrySettings]"


def cmd_trim(args: argparse.Namespace) -> int:
    from .lexicon import Lexicon

    with _open_graph(args) as graph:
        if not graph.count("asset"):
            raise SystemExit("the index has no project assets; build it with --project so usage can be checked")
        suggestions = trim_suggestions(graph, Lexicon.load())
    total = sum(item["listing_chars"] for item in suggestions)
    if args.json:
        lines = [f"+BlockedNames={name}" for item in suggestions for name in item["toolsets"]]
        print(json.dumps({"suggestions": suggestions, "listing_chars": total, "ini_section": TRIM_SECTION, "ini_lines": lines}, indent=1))
        return 0
    if not suggestions:
        print("every toolset domain has assets in this project; nothing to suggest")
        return 0
    print("; No asset in this project belongs to these domains. Hiding their toolsets removes")
    print(f"; about {total:,} characters from every list_toolsets reply. Review, then add to Config/DefaultGame.ini:")
    print(TRIM_SECTION)
    for item in suggestions:
        print(f"; {item['label']} ({item['listing_chars']:,} characters)")
        for name in item["toolsets"]:
            print(f"+BlockedNames={name}")
    return 0


# -- the prompt hook ---------------------------------------------------------------------------


def _option(argv: list[str], name: str) -> str | None:
    """The value of ``name value`` or ``name=value`` in ``argv``, read without argparse."""
    for index, item in enumerate(argv):
        if item == name and index + 1 < len(argv):
            return argv[index + 1]
        if item.startswith(name + "="):
            return item[len(name) + 1:]
    return None


HOOK_HELP = (
    "ucli hook is a Claude Code UserPromptSubmit hook: Claude Code runs it on every prompt with the event (JSON) on stdin,\n"
    "and it prints the context to add, or nothing. It never blocks a prompt and always exits 0. Option: --db <graph>.\n"
    "To register it for a project: ucli setup --project <Game.uproject> (it writes the hook to .claude/settings.local.json;\n"
    "--dry-run shows the change first). ucli doctor checks the entry, ucli demo shows what the hook adds, and\n"
    "{docs}claude-code-hook.md has the rest."
)


def hook_main(argv: list[str]) -> int:
    """``ucli hook``: exit 0 and print nothing but the hook's JSON, whatever happens.

    For a ``UserPromptSubmit`` hook, exit status 2 blocks the user's prompt, and that is
    what argparse does with an argument it does not know. So the hook reads its one option
    (``--db``) by hand, ignores the rest, and keeps every failure to itself, an import
    error in the rest of the package included.
    """
    try:
        if sys.stdin is None or sys.stdin.isatty():
            # A person at a terminal, not Claude Code (which pipes the event): explain, don't wait.
            from .paths import DOCS_URL

            print(HOOK_HELP.format(docs=DOCS_URL), file=sys.stderr)
            return 0
        from .hook import run_hook

        run_hook(sys.stdin, sys.stdout, db_path=_option(argv, "--db"))
    except BaseException:  # noqa: BLE001 - never get between a user and their prompt
        pass
    return 0


def cmd_hook(args: argparse.Namespace) -> int:
    return hook_main(["--db", args.db] if args.db else [])


# -- demo and doctor ---------------------------------------------------------------------------


def cmd_demo(args: argparse.Namespace) -> int:
    from .demo import run_demo

    requests = [text for text in (args.request or []) if text.strip()]
    if args.request and not requests:
        raise SystemExit("--request needs some text, for example: ucli demo --request \"connect two nodes in MC_Crane\"")
    return run_demo(sys.stdout, requests=requests or None, full=args.full, as_json=args.json)


def cmd_doctor(args: argparse.Namespace) -> int:
    from .doctor import FAIL, as_json, render_text, run_checks

    checks = run_checks(project=args.project)
    print(json.dumps(as_json(checks), indent=1) if args.json else render_text(checks))
    return 1 if any(check.status == FAIL for check in checks) else 0


# -- a running editor, by hand ----------------------------------------------------------------


def _editor_url(args: argparse.Namespace) -> str:
    """``--mcp``, else ``UCLI_MCP_URL``, else the editor of the project around this folder."""
    from .paths import find_project_file
    from .ue.engine import EditorNotRunning, default_mcp_url

    if args.mcp:
        return args.mcp
    try:
        return default_mcp_url(find_project_file())
    except EditorNotRunning as error:
        raise SystemExit(str(error)) from None


def _call_editor(args: argparse.Namespace, toolset: str, tool: str, arguments: dict[str, Any]) -> dict[str, Any]:
    from .mcp.client import McpClient, McpError, UnrealMcp

    url = _editor_url(args)
    client = None
    try:
        client = McpClient(url, timeout=args.timeout, allow_remote=args.allow_remote)
        client.initialize()
        return UnrealMcp(client).call(toolset, tool, arguments)
    except McpError as error:
        raise SystemExit(f"{error}\n(is the editor running with the project open? ucli doctor checks the connection)") from None
    finally:
        if client is not None:
            client.close()


def _result_text(result: dict[str, Any]) -> str:
    content = result.get("content")
    blocks = content if isinstance(content, list) else []
    return "\n".join(str(block.get("text", "")) for block in blocks if isinstance(block, dict) and block.get("type") == "text")


def _stdin_text() -> str:
    """All of stdin, as text: UTF-8, with or without the byte order mark Windows PowerShell puts in front.

    A pipe is read as bytes: on Windows, Python decodes one with the system's code page (cp1252
    and the like), which turns the mark and every non-ASCII character into other characters.
    Bytes that are not UTF-8 are decoded as the stream itself would; line ends become newlines,
    as in text mode.
    """
    stream = sys.stdin
    if stream is None:
        return ""
    raw = getattr(stream, "buffer", None)
    if raw is None:  # a text stream with no bytes under it
        return stream.read().lstrip("\ufeff")
    data = raw.read()
    try:
        text = data.decode("utf-8-sig")
    except UnicodeDecodeError:
        text = data.decode(getattr(stream, "encoding", None) or "utf-8", errors="replace")
    return text.replace("\r\n", "\n").replace("\r", "\n")


def _json_object(text: str | None) -> dict[str, Any]:
    """Tool arguments: inline JSON, ``-`` for stdin or ``@file``; none means ``{}``."""
    if text is None:
        return {}
    if text == "-":
        raw = _stdin_text()
    elif text.startswith("@"):
        with open(text[1:], encoding="utf-8-sig") as handle:
            raw = handle.read()
    else:
        raw = text
    try:
        value = json.loads(raw.strip() or "{}")
    except ValueError as error:
        raise SystemExit(f"the arguments are not valid JSON ({error}). Quoting JSON is easier from a file: ucli call <tool> @arguments.json") from None
    if not isinstance(value, dict):
        raise SystemExit('the arguments must be a JSON object, such as {"assetPath": "/Game/Maps/Main"}')
    return value


def cmd_call(args: argparse.Namespace) -> int:
    toolset, dot, tool = args.tool.rpartition(".")
    if not dot or not toolset or not tool:
        raise SystemExit(f"{args.tool!r} is not a full tool name: give <toolset name>.<tool name>, for example unrealcli.Router.route")
    result = _call_editor(args, toolset, tool, _json_object(args.arguments))
    if args.json:
        print(json.dumps(result, indent=1))
    else:
        text = _result_text(result)
        if text:
            print(text)
    return 1 if result.get("isError") else 0


def _python_source(value: str) -> str:
    if value == "-":
        return _stdin_text()
    if os.path.isfile(value):
        with open(value, encoding="utf-8-sig") as handle:
            return handle.read()
    if value.lower().endswith(".py") and not any(mark in value for mark in "\n;()="):
        raise SystemExit(f"no such file: {os.path.abspath(value)}")  # a path, not code: running it would only raise NameError
    return value


def _return_value(text: str) -> str | None:
    """The value of the last expression, when the reply is nothing but ``{"returnValue": ...}``."""
    try:
        parsed = json.loads(text)
    except ValueError:
        return None
    if isinstance(parsed, dict) and set(parsed) == {"returnValue"}:
        value = parsed["returnValue"]
        return value if isinstance(value, str) else json.dumps(value, indent=1)
    return None


def cmd_py(args: argparse.Namespace) -> int:
    source = _python_source(args.code)
    result = _call_editor(args, PYTHON_TOOLSET, PYTHON_TOOL, {"script": {"content": source, "language": "Python"}})
    if args.json:
        print(json.dumps(result, indent=1))
    else:
        text = _result_text(result)
        value = None if result.get("isError") else _return_value(text)
        if value is not None or text:
            print(value if value is not None else text)
    return 1 if result.get("isError") else 0


# -- maintainers -------------------------------------------------------------------------------


def cmd_cards(args: argparse.Namespace) -> int:
    from .bench.cards import write_cards

    with _open_graph(args) as graph:
        counts = write_cards(graph, args.out)
    print(f"wrote {counts['toolsets']} toolset cards and an index of {counts['tools']} tools to {args.out}")
    return 0


def cmd_sandbox(args: argparse.Namespace) -> int:
    from .paths import PluginNotFound, plugin_dir
    from .ue.engine import EngineNotFound, find_engine_root
    from .ue.sandbox import SandboxError, create_sandbox

    plugins = None
    if not args.no_plugin:
        try:
            # The project lists the folder that holds UnrealCLI/, as AdditionalPluginDirectories expects.
            plugins = os.path.dirname(plugin_dir(args.plugin_dir))
        except PluginNotFound as error:
            raise SystemExit(f"{error}\n(or pass --no-plugin for a sandbox without UnrealCLI)") from None
    if not (args.engine or os.environ.get("UCLI_ENGINE")):
        raise SystemExit("give --engine <engine root> (or set UCLI_ENGINE)")
    try:
        engine = find_engine_root(None, args.engine)
        path = create_sandbox(engine, args.out, engine_association=args.association, plugin_dir=plugins)
    except (EngineNotFound, SandboxError) as error:
        raise SystemExit(str(error)) from None
    print(f"created {path}")
    _note_plugin_user(path, plugins)
    print("Template content belongs to Epic: keep this folder out of version control.")
    print(f"Next: ucli index --project \"{path}\"")
    return 0


def _note_plugin_user(project: str, plugins: str | None) -> None:
    """List a new project that loads the shared plugin copy of a regular install, so ucli uninstall of another one keeps the copy."""
    from .paths import add_plugin_user, assembled_plugin_dir, plugin_users_path, same_path

    if not plugins or not same_path(plugins, os.path.dirname(assembled_plugin_dir())):
        return
    try:
        add_plugin_user(project)
    except OSError as error:
        print(f"note: could not list {project} in {plugin_users_path()} ({error}); ucli uninstall of another project may "
              "remove the plugin copy it loads (ucli index puts it back)", file=sys.stderr)


def cmd_legacy_coverage(args: argparse.Namespace) -> int:
    from . import legacy
    from .catalog import Catalog

    with open(args.registry, encoding="utf-8") as handle:
        old = Catalog.from_legacy_registry(json.load(handle))
    if args.reviewed:
        with open(args.reviewed, encoding="utf-8") as handle:
            reviewed = json.load(handle)
        with _open_graph(args) as graph:
            problems = legacy.check_reviewed(graph, old, reviewed["rows"])
            engine = str(graph.get_meta("engine_version") or "unknown")
        for kind, entries in problems.items():
            print(f"{kind}: {len(entries)}  {', '.join(entries[:8])}{' ...' if len(entries) > 8 else ''}")
        if problems:
            print("the reviewed table does not match the catalog and registry; fix it before publishing")
            return 1
        totals = {status: sum(1 for row in reviewed["rows"] if row["status"] == status) for status in legacy.REVIEWED_STATUSES}
        print(f"{len(reviewed['rows'])} legacy commands: {totals['covered']} covered, {totals['partial']} partial, {totals['unique']} unique")
        if args.out:
            with open(args.out, "w", encoding="utf-8") as handle:
                handle.write(legacy.render_reviewed(reviewed["rows"], engine, str(reviewed.get("method") or ""), list(reviewed.get("gaps") or [])))
            print(f"wrote {args.out}")
        return 0
    with _open_graph(args) as graph:
        rows = legacy.coverage(graph, old)
        engine = str(graph.get_meta("engine_version") or "unknown")
    summary = legacy.summarize(rows)
    totals = {status: sum(counts[status] for counts in summary.values()) for status in (legacy.SAME_NAME, legacy.CLOSE, legacy.NONE)}
    print(f"{len(rows)} legacy commands: {totals[legacy.SAME_NAME]} same name, {totals[legacy.CLOSE]} close, {totals[legacy.NONE]} none found")
    for domain, counts in summary.items():
        print(f"  {domain:14} same {counts[legacy.SAME_NAME]:3}  close {counts[legacy.CLOSE]:3}  none {counts[legacy.NONE]:3}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            handle.write(legacy.render_markdown(rows, engine))
        print(f"wrote {args.out}")
    if args.json:
        with open(args.json, "w", encoding="utf-8") as handle:
            json.dump([row.as_dict() for row in rows], handle, indent=1)
    return 0


# -- the parser --------------------------------------------------------------------------------


def _wrap(text: str) -> str:
    """Paragraphs wrapped to the terminal (argparse keeps a raw description as written)."""
    width = max(60, min(shutil.get_terminal_size().columns - 2, 98))  # argparse wraps its own text to the same width
    return "\n\n".join(textwrap.fill(" ".join(paragraph.split()), width) for paragraph in text.strip().split("\n\n"))


def _command(sub: argparse._SubParsersAction, name: str, run: Any, summary: str, description: str, examples: list[str]) -> argparse.ArgumentParser:
    parser = sub.add_parser(
        name,
        help=summary,
        description=_wrap(description),
        epilog="examples:\n" + "\n".join(f"  {line}" for line in examples),
        formatter_class=argparse.RawDescriptionHelpFormatter,
    )
    parser.set_defaults(run=run)
    return parser


ABOUT = (
    "UnrealCLI reads a request before the model does and hands it a short list of candidate Unreal Engine 5.9 editor tools, "
    "with the named assets already resolved: a decision engine and a knowledge graph in front of the engine's own "
    "MCP tools. New here? Start with: ucli demo"
)


def _listing(sub: argparse._SubParsersAction) -> str:
    """The commands by group, with their one-line help, for the top-level help."""
    helps = {str(getattr(action, "dest", "")): str(action.help or "") for action in getattr(sub, "_choices_actions", [])}
    names = list(sub.choices)
    width = max(len(name) for name in names) + 2
    known = set(START_COMMANDS + EVERYDAY_COMMANDS + MAINTAINER_COMMANDS)
    lines: list[str] = []
    for title, members in (
        ("Start here", START_COMMANDS),
        ("Everyday commands", EVERYDAY_COMMANDS),
        ("More commands", tuple(name for name in names if name not in known)),
        ("Maintainer commands", MAINTAINER_COMMANDS),
    ):
        rows = [f"  {name:{width}}{helps.get(name, '')}" for name in members if name in sub.choices]
        if rows:
            lines += [f"{title}:", *rows, ""]
    return "\n".join(lines).rstrip()


def _add_more_commands(sub: argparse._SubParsersAction) -> None:
    """Commands from other modules: the benchmarks, and ``ucli.extras_cli`` when it exists.

    A missing ``extras_cli`` is normal. A module that fails to load costs only its own
    commands, with a one-line warning (``UCLI_DEBUG=1`` raises instead), so one broken
    piece cannot take the whole command line down.
    """
    def add(load: Any, what: str) -> None:
        try:
            load()
        except Exception as error:  # noqa: BLE001
            if _debug():
                raise
            print(f"ucli: the {what} commands could not be loaded ({type(error).__name__}: {error})", file=sys.stderr)

    def bench() -> None:
        from .bench.cli import add_bench_parser

        add_bench_parser(sub)

    def extras() -> None:
        import importlib

        name = f"{__package__}.extras_cli"
        try:
            module = importlib.import_module(name)
        except ModuleNotFoundError as error:
            if error.name == name:
                return  # not there: nothing to add
            raise
        module.add_extra_parsers(sub)

    add(bench, "bench")
    add(extras, "extra")


def build_parser() -> argparse.ArgumentParser:
    from .paths import DOCS_URL, README_URL  # a regular install carries no README or docs folder: the guides are online

    parser = argparse.ArgumentParser(
        prog="ucli",
        usage="ucli <command> [options]",
        formatter_class=argparse.RawDescriptionHelpFormatter,
        epilog=(
            'Run "ucli <command> --help" for a command\'s options and examples. UCLI_DEBUG=1 shows full tracebacks.\n'
            f"Guides: {README_URL}\n"
            f"        {DOCS_URL}clients.md, claude-code-hook.md, unreal-plugin.md"
        ),
    )
    parser.add_argument("--version", action="version", version=f"ucli {__version__} (Python {sys.version.split()[0]})")
    # prog: without it a command's usage line would start with the top-level usage text.
    sub = parser.add_subparsers(dest="command", metavar="<command>", prog="ucli", help=argparse.SUPPRESS, required=True)

    demo = _command(
        sub, "demo", cmd_demo, "see what an agent receives, on an invented catalog (no engine needed)",
        "Builds a throwaway knowledge graph from an invented tool catalog and project (no Unreal Engine, model or "
        "network needed) and runs three requests through the real router and prompt hook: a change that names an "
        "asset, a question the project graph answers, and a prompt the hook stays out of. For each it prints what "
        "Claude Code would receive and why. The temporary graph is removed afterward.",
        ["ucli demo", 'ucli demo --request "connect two nodes in MC_Crane"'],
    )
    demo.add_argument("--request", action="append", metavar="TEXT", help="run your own text against the invented catalog instead (repeatable)")
    demo.add_argument("--full", action="store_true", help="print long payloads whole instead of cutting them at a screen")
    demo.add_argument("--json", action="store_true", help="print the examples as JSON")

    doctor = _command(
        sub, "doctor", cmd_doctor, "check the setup: Python, plugin, engine, graph, Claude Code hook, editor",
        "Checks what UnrealCLI needs, in the order you meet it: Python, the plugin files, the project, its engine "
        "(5.9 or newer), the knowledge graph the prompt hook reads from this folder, the Claude Code hook entry, a "
        "running editor's MCP server and the route instruction in Config/DefaultGame.ini. Each check prints one "
        "line, and one line of fix when something is wrong. Exits 1 when something must be fixed; warnings are "
        "optional pieces. It changes nothing.",
        ["ucli doctor", "ucli doctor --project C:/Work/Game/Game.uproject --json"],
    )
    doctor.add_argument("--project", help="the .uproject (or its folder) to check (default: the one in or above the current folder)")
    doctor.add_argument("--json", action="store_true", help="print the checks as JSON")

    index = _command(
        sub, "index", cmd_index, "build the knowledge graph from a project, a running editor or a snapshot",
        "Builds the knowledge graph the router reads: the editor's tool catalog, the class hierarchy and the "
        "project's assets with their references. By default it starts the editor headless on the project (no "
        "window, usually 15-90 s; project content is only read) with the UnrealCLI plugin's Python. --mcp reads the "
        "catalog from an editor that is already running instead (no assets), and --snapshot rebuilds from a file an "
        "earlier run kept.\n\nThe graph goes to <Project>/Saved/UnrealCLI/graph.db unless --db or UCLI_DB says "
        "otherwise. It holds text from your engine install: keep it out of version control. Rebuild it after "
        "enabling plugins or adding many assets.",
        ["ucli index --project C:/Work/Game/Game.uproject", "ucli index --mcp --project C:/Work/Game/Game.uproject"],
    )
    index.add_argument("--project", help="path to a .uproject or its folder (default: the one in or above the current folder)")
    index.add_argument("--engine", help="engine root (default: UCLI_ENGINE, else from the project's EngineAssociation)")
    source = index.add_mutually_exclusive_group()
    source.add_argument(
        "--mcp", nargs="?", const="", default=None, metavar="URL",
        help="read the tool catalog from a running editor instead (default URL: UCLI_MCP_URL, else the editor that has this project open)",
    )
    source.add_argument("--snapshot", help="build from a snapshot JSON written earlier")
    index.add_argument("--allow-remote", action="store_true", help="with --mcp: allow an MCP server that is not on this machine")
    index.add_argument("--db", help="where to write the graph (default: UCLI_DB, else <Project>/Saved/UnrealCLI/graph.db)")
    index.add_argument("--no-assets", action="store_true", help="index tools only")
    index.add_argument("--exclude", action="append", default=[], metavar="PREFIX", help="leave out toolsets whose name starts with this (repeatable)")
    index.add_argument("--keep-snapshot", action="store_true", help="keep the intermediate snapshot JSON")
    index.add_argument("--plugin-dir", help="the plugin/UnrealCLI folder to run (default: this checkout's, or the copy a regular install carries)")
    index.add_argument("--force", action="store_true", help="export headless even when an editor has the project open")
    index.add_argument("--timeout", type=positive_int, default=900, metavar="SECONDS", help="how long the headless editor may run (default: 900)")

    route = _command(
        sub, "route", cmd_route, "the decision and the context pack for one request",
        "Runs one request through the decision engine and the knowledge graph and prints the context pack a model "
        "would get: candidate tools as compact signatures, the named assets with their object paths, and one "
        "example call. --explain shows the decision and why each tool was chosen; --as-hook routes the way the "
        "prompt hook does, staying silent unless something ties the request to Unreal; --json prints everything "
        "for scripts.",
        ['ucli route --explain "set the roughness on MI_Rock to 0.4"', 'ucli route --as-hook --json "run the tests"'],
    )
    route.add_argument("request", nargs="+", help="the request, in plain words")
    route.add_argument("--db", help="the graph to read (default: UCLI_DB, else the project's graph)")
    route.add_argument("-k", type=positive_int, help="tools in the pack (default: chosen by the decision engine)")
    route.add_argument("--budget", type=positive_int, metavar="TOKENS", help="token budget for the pack")
    route.add_argument("--json", action="store_true", help="print the decision, tools and pack as JSON")
    route.add_argument("--explain", action="store_true", help="show why each tool was chosen")
    route.add_argument("--as-hook", action="store_true", help="route the way the prompt hook does: silent unless something ties the request to Unreal")
    route.add_argument("--json-schemas", action="store_true", help="exact input schemas instead of compact signatures")
    route.add_argument("--tokenizer", default="ratio", choices=["ratio", "structural", "anthropic"], help="how pack tokens are counted (anthropic calls the API)")

    route.add_argument("--vectors", action="store_true", help="blend vector search into the text match (optional extra; run ucli vectors build first)")

    vectors = _command(
        sub, "vectors", cmd_vectors, "match tools by meaning: build the vector index, search it (optional extra)",
        "Vector search over the tool catalog, off unless asked for. build embeds every tool of the graph with a small "
        "local model (all-MiniLM-L6-v2, on the CPU; the first build downloads it, 83 MB) into a sqlite-vec index "
        "next to the graph. search ranks tools for some words by vectors alone, by BM25 alone, or by both blended. "
        "ucli route --vectors uses the blend inside the full router. Needs the vectors extra; the index is derived "
        "from engine text, so keep it out of version control like the graph.",
        ["ucli vectors build", 'ucli vectors search "make the mesh see-through"', 'ucli vectors search --mode bm25 "make the mesh see-through"', 'ucli route --vectors "make SM_Door see-through"'],
    )
    vectors.add_argument("what", choices=["build", "search"], help="what to do")
    vectors.add_argument("request", nargs="*", help="for search: what to look for, in plain words")
    vectors.add_argument("--mode", choices=["hybrid", "vector", "bm25"], default="hybrid", help="how to match (default: hybrid)")
    vectors.add_argument("-k", type=positive_int, default=10, help="tools to list (default: 10)")
    vectors.add_argument("--json", action="store_true", help="print the tools as JSON")
    vectors.add_argument("--db", help="the graph to read (default: UCLI_DB, else the project's graph)")

    graph = _command(
        sub, "graph", cmd_graph, "ask the project graph: refs, deps, tools, find, stats",
        "Answers questions from the knowledge graph without an editor: refs (what references an asset, several hops "
        "out), deps (what it depends on), tools (the tools that take its class), find (assets whose names match some "
        "words) and stats (what the graph holds and when it was built). The graph is a snapshot: rebuild it with "
        "ucli index after big changes.",
        ["ucli graph refs T_Rock_D --depth 3", "ucli graph find rock --json"],
    )
    graph.add_argument("what", choices=["stats", "refs", "deps", "tools", "find"], help="the question")
    graph.add_argument("name", nargs="?", default="", help="an asset name or package path (a class name for tools, words for find)")
    graph.add_argument("--depth", type=positive_int, default=1, help="hops to follow for refs and deps (default: 1)")
    graph.add_argument("--json", action="store_true", help="print the answer as JSON")
    graph.add_argument("--db", help="the graph to read")

    tool_map_parser = _command(
        sub, "map", cmd_map, "a static, name-only map of every tool",
        "Prints every toolset with the names of its tools and nothing else: a compact map to pin in a system prompt, "
        "CLAUDE.md or a skill, so a model can pick tools by name and ask for only the schemas it needs.",
        ["ucli map --out tool-map.txt", "ucli map --json"],
    )
    tool_map_parser.add_argument("--out", help="write the map to this file instead of printing it")
    tool_map_parser.add_argument("--json", action="store_true", help="the map as JSON: {toolsets: [{toolset, tools}]}")
    tool_map_parser.add_argument("--db", help="the graph to read")

    trim = _command(
        sub, "trim", cmd_trim, "suggest toolsets this project could hide from agents",
        "Lists toolsets whose whole domain has no asset in this project, and prints the Config/DefaultGame.ini lines "
        "that hide them through Epic's own Toolset Registry settings. Every hidden toolset shortens every "
        "list_toolsets reply for every client. Review the list before using it. Needs a graph built with "
        "--project, which holds the assets.",
        ["ucli trim", "ucli trim --json"],
    )
    trim.add_argument("--json", action="store_true", help="print the suggestions and the ini lines as JSON")
    trim.add_argument("--db", help="the graph to read")

    hook = _command(
        sub, "hook", cmd_hook, "the Claude Code prompt hook (reads the event on stdin, always exits 0)",
        "The Claude Code UserPromptSubmit hook. Claude Code runs it on every prompt with the event on stdin; it adds "
        "the context pack when something ties the prompt to the Unreal editor and stays silent otherwise. It never "
        "blocks or changes a prompt and always exits 0. ucli setup registers it in the project's "
        ".claude/settings.local.json, and ucli doctor checks the entry; UCLI_HOOK=off silences it.",
        [
            "ucli setup --project C:/Work/Game/Game.uproject      (registers the hook, with the gateway and the plugin)",
            "ucli hook --db C:/Work/Game/Saved/UnrealCLI/graph.db  (what the entry runs, with the event on stdin)",
        ],
    )
    hook.add_argument("--db", help="the graph to read (default: UCLI_DB, else the graph of the project the prompt's folder is in)")

    call = _command(
        sub, "call", cmd_call, "call one editor tool through a running editor's MCP server",
        "Calls one tool by its full name (the toolset's name, a dot, the tool's name) through the call_tool "
        "meta-tool of a running editor's MCP server, and prints the text it returns. The arguments are a JSON "
        "object: inline, - to read stdin, or @file.json. The editor is --mcp URL, else UCLI_MCP_URL, else the editor "
        "that has the project in or above this folder open. Exits 1 when the tool reports an error.\n\n"
        "A file works in every shell. Inline JSON needs the shell's own quoting: the examples below show it for each.",
        [
            "ucli call unrealcli.Router.route @args.json      (args.json holds {\"request\": \"what uses T_Rock_D?\"})",
            'ucli call unrealcli.Router.route \'{"request": "what uses T_Rock_D?"}\'        (bash, zsh, PowerShell 7.3 and newer)',
            'ucli call unrealcli.Router.route \'{\\"request\\": \\"what uses T_Rock_D?\\"}\'    (Windows PowerShell 5.1)',
            'ucli call unrealcli.Router.route "{\\"request\\": \\"what uses T_Rock_D?\\"}"    (cmd)',
            "ucli call EditorToolset.MaterialInstanceToolset.SetScalarParameter @arguments.json",
        ],
    )
    call.add_argument("tool", help="<toolset name>.<tool name>")
    call.add_argument("arguments", nargs="?", help="a JSON object, - for stdin, or @file.json (default: {})")
    py = _command(
        sub, "py", cmd_py, "run Python inside a running editor",
        "Runs a Python file, or code given inline or on stdin (-), inside a running editor through the engine's "
        "Python scripting tool, and prints the value of the last expression, or the text the tool returns. The "
        "editor is found as for ucli call. The code runs with the editor's full access: it can change and save "
        "the project.",
        ['ucli py "import unreal; unreal.SystemLibrary.get_engine_version()"', "ucli py tools/list_levels.py"],
    )
    py.add_argument("code", help="a .py file, Python code, or - for stdin")
    for parser_ in (call, py):
        parser_.add_argument("--mcp", metavar="URL", help="the editor's MCP address (default: UCLI_MCP_URL, else the editor of this project)")
        parser_.add_argument("--allow-remote", action="store_true", help="allow an MCP server that is not on this machine")
        parser_.add_argument("--timeout", type=positive_int, default=120, metavar="SECONDS", help="how long to wait for the reply (default: 120)")
        parser_.add_argument("--json", action="store_true", help="print the raw MCP result")

    sandbox = _command(
        sub, "sandbox", cmd_sandbox, "create the Third Person sandbox project from your engine's templates",
        "Creates the project the published measurements were taken on: Epic's Third Person template plus a few "
        "template content packs, copied from your own engine install into an empty folder, with the UnrealCLI "
        "plugin enabled (--no-plugin leaves it out). Template content belongs to Epic: keep the folder out of "
        "version control.",
        ['ucli sandbox --engine "C:/Program Files/Epic Games/UE_5.9" --out C:/ue/Sandbox', "ucli index --project C:/ue/Sandbox/Sandbox.uproject"],
    )
    sandbox.add_argument("--out", required=True, help="an empty folder to create the project in (use a short path)")
    sandbox.add_argument("--engine", help="engine root (or set UCLI_ENGINE)")
    sandbox.add_argument("--association", default="5.9", help="EngineAssociation to write into the .uproject")
    sandbox.add_argument("--no-plugin", action="store_true", help="do not enable the UnrealCLI plugin in the sandbox")
    sandbox.add_argument("--plugin-dir", help="the plugin/UnrealCLI folder to load (default: this checkout's, or the copy a regular install carries)")

    cards = _command(
        sub, "cards", cmd_cards, "write catalog cards for labeling an eval set (engine text: never commit)",
        "Writes one card per toolset and an index of every tool, for the people or agents who label routing eval "
        "requests. The cards hold your engine's tool descriptions: keep them local and never commit them.",
        ["ucli cards --out .ucli/cards"],
    )
    cards.add_argument("--out", required=True, help="the folder to write the cards to")
    cards.add_argument("--db", help="the graph to read")

    coverage = _command(
        sub, "legacy-coverage", cmd_legacy_coverage, "compare the old UE 5.7 bridge commands with the engine's own tools",
        "Matches each command of the legacy UE 5.7 bridge against the 5.9 tool catalog by name, or checks a "
        "reviewed table against the catalog and renders the comparison page from it.",
        [
            "ucli legacy-coverage --registry evals/legacy/generated-registry.json",
            "ucli legacy-coverage --registry evals/legacy/generated-registry.json --reviewed evals/legacy/coverage_ue59.json --out docs/legacy-coverage.md",
        ],
    )
    coverage.add_argument("--registry", required=True, help="evals/legacy/generated-registry.json")
    coverage.add_argument("--out", help="write a Markdown table")
    coverage.add_argument("--json", help="write the rows as JSON")
    coverage.add_argument("--reviewed", help="a reviewed table (evals/legacy/coverage_ue59.json): check it against the catalog and render the page from it")
    coverage.add_argument("--db", help="the graph to read")

    _add_more_commands(sub)
    parser.description = _wrap(ABOUT) + "\n\n" + _listing(sub)
    parser._ucli_commands = sub  # type: ignore[attr-defined] - for the unknown-command check in main()
    return parser


# -- running a command -------------------------------------------------------------------------


def _friendly(error: BaseException) -> str | None:
    """A one-line message for an error the user can act on, or None for a bug (keep the traceback)."""
    import sqlite3

    if isinstance(error, sqlite3.Error):
        text = f"the knowledge graph could not be used ({error}). If it is damaged or was built by another version, {REBUILD}"
    elif isinstance(error, OSError):
        where = " -> ".join(str(name) for name in (error.filename, error.filename2) if name)
        text = (error.strerror or str(error)) + (f": {where}" if where and where not in str(error.strerror or "") else "")
    elif isinstance(error, json.JSONDecodeError):
        text = f"a file is not valid JSON ({error})"
    elif type(error).__module__.split(".")[0] == __package__:
        text = str(error) or type(error).__name__  # the package's own errors are written for the user
    else:
        return None
    return "ucli: " + " ".join(text.split())


def _check_command(parser: argparse.ArgumentParser, argv: list[str]) -> None:
    """An unknown command gets a suggestion instead of argparse's list of every choice."""
    import difflib

    sub = getattr(parser, "_ucli_commands", None)
    first = next((item for item in argv if not item.startswith("-")), None)
    if sub is None or first is None or argv.index(first) != 0 or first in sub.choices:
        return
    close = difflib.get_close_matches(first, list(sub.choices), n=1, cutoff=0.6)
    hint = f"; did you mean {close[0]!r}?" if close else ""
    parser.error(f"unknown command {first!r}{hint} (ucli --help lists them)")


def _quiet_stdout() -> None:
    """After a closed pipe (``ucli map | head``): send what is left nowhere, quietly."""
    try:
        devnull = os.open(os.devnull, os.O_WRONLY)
        os.dup2(devnull, sys.stdout.fileno())
    except (OSError, ValueError):
        pass


def guard_command(argv: list[str]) -> int:
    """``ucli guard``, the Claude Code ``PreToolUse`` hook in ``ucli.guard``: exit 0 whatever happens.

    Exit status 2 from a ``PreToolUse`` hook blocks the tool call, so, like ``ucli hook``,
    it runs before argparse and before anything else of the command line can fail.
    """
    try:
        from .guard import guard_main
    except Exception:  # noqa: BLE001 - never block a tool call, even from a broken install
        return 0
    return guard_main(argv)


def main(argv: list[str] | None = None) -> int:
    argv = list(sys.argv[1:] if argv is None else argv)
    if argv[:1] == ["hook"]:
        return hook_main(argv[1:])  # before argparse, which exits 2 on an unknown argument
    if argv[:1] == ["guard"]:
        return guard_command(argv[1:])
    if sys.version_info < (3, 11):
        print(f"ucli needs Python 3.11 or newer; this is Python {sys.version.split()[0]} ({sys.executable})", file=sys.stderr)
        return 1
    for stream in (sys.stdout, sys.stderr):
        if hasattr(stream, "reconfigure"):
            try:
                stream.reconfigure(encoding="utf-8", errors="replace")
            except (ValueError, OSError):
                pass
    parser = build_parser()
    if not argv:
        parser.print_help()
        return 2
    _check_command(parser, argv)
    args = parser.parse_args(argv)
    try:
        return int(args.run(args) or 0)
    except KeyboardInterrupt:
        if _debug():
            raise
        print("ucli: interrupted", file=sys.stderr)
        return 130
    except BrokenPipeError:
        _quiet_stdout()
        return 1
    except Exception as error:  # noqa: BLE001 - sorted below: actionable errors get a message, bugs keep their traceback
        message = _friendly(error)
        if message is None or _debug():
            raise
        print(message, file=sys.stderr)
        return 1


if __name__ == "__main__":
    sys.exit(main())
