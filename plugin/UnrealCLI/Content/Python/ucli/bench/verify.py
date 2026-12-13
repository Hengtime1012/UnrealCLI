"""Check the knowledge graph's reference edges against the live Asset Registry.

Lookups such as "what uses this texture?" are answered from the graph. The routing eval
cannot say whether those answers are right: its labels name tools, not answers. This
check can. For every indexed asset it asks the running editor, through Epic's own
``GetReferencers`` and ``GetDependencies`` tools, what references it and what it depends
on, and compares the two sets with the graph's one-hop edges.

Two differences are by design, so they are counted on their own instead of as errors:

* A level's own placed actors reference the level. The engine's tool lists them; lookups
  here leave them out, because they are the level's contents, not users of it.
* The Asset Registry records a dependency even when its target is gone. The engine's tool
  lists assets, so it leaves such a target out; the graph keeps it, marked as a stale
  reference. Each one is confirmed with the engine's ``Exists`` tool.

Only project content (``/Game/...``) is compared: engine and plugin packages are outside
the index by design. A mismatch is counted per asset and per edge, and a few asset
package paths are kept as examples (paths are project identifiers, not engine text).
"""

from __future__ import annotations

import datetime
import json
from typing import Any

from ..graph import query
from ..graph.store import Graph, Node
from ..mcp.client import McpClient, McpError, UnrealMcp, wait_for_tools

ASSET_TOOLSET = "EditorToolset.AssetToolset"
PROJECT_ROOT = "/Game/"
MAX_EXAMPLES = 5


def _return_value(result: dict[str, Any]) -> Any:
    structured = result.get("structuredContent")
    if isinstance(structured, dict) and "returnValue" in structured:
        return structured["returnValue"]
    text = "\n".join(str(block.get("text", "")) for block in result.get("content") or [] if block.get("type") == "text")
    try:
        value = json.loads(text)
    except ValueError:
        return None
    return value.get("returnValue") if isinstance(value, dict) else value


def _packages(value: Any) -> set[str] | None:
    """Package paths under the project root from a tool's list of paths, or None if it is not a list."""
    if not isinstance(value, list):
        return None
    return {str(path).split(".", 1)[0] for path in value if str(path).startswith(PROJECT_ROOT)}


def compare(graph: Graph, node: Node, live_referencers: set[str], live_dependencies: set[str]) -> dict[str, Any]:
    """One asset's graph edges against what the live tools returned for it.

    Returns per relation the edges ``missing`` from the graph and ``extra`` in it, plus the
    two differences that are by design: the level's ``own_actors`` among the live
    referencers, and the ``stale`` targets the graph keeps apart.
    """
    own_actors = {
        actor.key
        for actor in graph.nodes_by_ids(source for _kind, source, _weight in graph.in_edges(node.id, ["in_level"])).values()
    }
    mine_referencers = {item.key for item, _hops in query.referencers(graph, node, 1) if item.key.startswith(PROJECT_ROOT)}
    targets = [item for item, _hops in query.dependencies(graph, node, 1) if item.key.startswith(PROJECT_ROOT)]
    stale = {item.key for item in targets if query.is_stale(item)}
    mine_dependencies = {item.key for item in targets} - stale
    listed_referencers = live_referencers - own_actors
    return {
        "referencers": {"live": len(live_referencers), "missing": listed_referencers - mine_referencers, "extra": mine_referencers - listed_referencers},
        "dependencies": {"live": len(live_dependencies), "missing": live_dependencies - mine_dependencies - stale, "extra": mine_dependencies - live_dependencies},
        "own_actors": live_referencers & own_actors,
        "stale": stale,
        "stale_listed_live": stale & live_dependencies,
    }


def _exists(unreal: UnrealMcp, package: str) -> bool | None:
    """What the engine's own tool says about a package path; None when it gives no yes or no."""
    try:
        value = _return_value(unreal.call(ASSET_TOOLSET, "Exists", {"path": package}))
    except McpError:
        return None
    return value if isinstance(value, bool) else None


def verify_references(url: str, graph: Graph, limit: int = 0, progress: Any = None) -> dict[str, Any]:
    wait_for_tools(url)
    client = McpClient(url, timeout=120)
    client.initialize()
    try:
        unreal = UnrealMcp(client)
        assets = [node for node in graph.nodes("asset") if node.data.get("class") and node.key.startswith(PROJECT_ROOT)]
        if limit:
            assets = assets[:limit]
        totals: dict[str, dict[str, Any]] = {
            "referencers": {"assets_exact": 0, "live_edges": 0, "missing_in_graph": 0, "extra_in_graph": 0, "examples": []},
            "dependencies": {"assets_exact": 0, "live_edges": 0, "missing_in_graph": 0, "extra_in_graph": 0, "examples": []},
        }
        own_actors = 0
        stale_edges = 0
        stale_targets: set[str] = set()
        stale_listed_live = 0
        failed = 0
        holders: dict[str, set[str]] = {}  # stale target -> the assets that reference it
        exact_dependencies: set[str] = set()
        for index, node in enumerate(assets):
            live_referencers = _packages(_return_value(unreal.call(ASSET_TOOLSET, "GetReferencers", {"assetPath": node.key})))
            live_dependencies = _packages(_return_value(unreal.call(ASSET_TOOLSET, "GetDependencies", {"assetPath": node.key})))
            if live_referencers is None or live_dependencies is None:
                failed += 1
                continue
            found = compare(graph, node, live_referencers, live_dependencies)
            own_actors += len(found["own_actors"])
            stale_edges += len(found["stale"])
            stale_targets |= found["stale"]
            stale_listed_live += len(found["stale_listed_live"])
            for target in found["stale"]:
                holders.setdefault(target, set()).add(node.key)
            for kind, table in totals.items():
                missing, extra = found[kind]["missing"], found[kind]["extra"]
                # A target the graph calls stale but the engine lists is a wrong label: the
                # asset holding it does not match, whatever the two edge counts say.
                mislabeled = found["stale_listed_live"] if kind == "dependencies" else set()
                table["live_edges"] += found[kind]["live"]
                table["missing_in_graph"] += len(missing)
                table["extra_in_graph"] += len(extra)
                if not missing and not extra and not mislabeled:
                    table["assets_exact"] += 1
                    if kind == "dependencies":
                        exact_dependencies.add(node.key)
                elif len(table["examples"]) < MAX_EXAMPLES:
                    table["examples"].append({"asset": node.key, "missing_in_graph": len(missing), "extra_in_graph": len(extra), "stale_labels_contradicted": len(mislabeled)})
            if progress:
                progress(index + 1, len(assets))
        # Ask the engine about each stale target. A control question about an asset that
        # certainly exists shows whether the tool answers package paths at all.
        control = _exists(unreal, assets[0].key) if assets else None
        answers = {package: _exists(unreal, package) for package in sorted(stale_targets)} if control is True else {}
        # A target the graph calls stale but the engine finds is a wrong label as well: the
        # assets that hold it do not match, even if the dependency tool left the target out.
        table = totals["dependencies"]
        found_by_asset: dict[str, int] = {}
        for package, value in answers.items():
            if value is True:
                for asset in holders.get(package, ()):
                    found_by_asset[asset] = found_by_asset.get(asset, 0) + 1
        for asset, count in sorted(found_by_asset.items()):
            if asset in exact_dependencies:
                table["assets_exact"] -= 1
                if len(table["examples"]) < MAX_EXAMPLES:
                    table["examples"].append({"asset": asset, "missing_in_graph": 0, "extra_in_graph": 0, "stale_labels_contradicted": count})
        return {
            "measured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "server": client.server_info,
            "graph_built": graph.get_meta("generated_at"),
            "assets_checked": len(assets) - failed,
            "calls_that_failed": failed,
            "scope": f"one-hop edges between packages under {PROJECT_ROOT}",
            **totals,
            "level_own_placed_actors_left_out": own_actors,
            "stale_references": {
                "edges": stale_edges,
                "targets": len(stale_targets),
                "listed_by_the_live_tool": stale_listed_live,
                "checked_with_exists": control is True,
                "confirmed_absent": sum(1 for value in answers.values() if value is False),
                "found_to_exist": sum(1 for value in answers.values() if value is True),
            },
        }
    finally:
        client.close()
