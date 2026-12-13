"""Read-only questions the knowledge graph can answer by traversal.

These are the multi-hop queries that make the graph more than a lookup table:

* ``referencers`` / ``dependencies`` follow ``depends_on`` edges as many hops as asked,
  which takes one tool call per hop per asset when asked of the live editor;
* ``tools_for_class`` walks ``asset -> class -> superclass`` and then the reversed
  ``takes`` edge, so a material instance finds tools written for any material;
* ``producers_for`` follows ``returns`` edges backwards to find the tool that hands out
  a handle another tool needs.

A few queries are single SQL statements over the store's tables rather than calls to
``Graph`` methods, because the walk has to look at two kinds of edge at once (the level
cycle in ``referencers``) or because the whole project is answered in one pass
(``unused_assets``).
"""

from __future__ import annotations

import json
import math
from collections import Counter
from typing import Any, Iterable

from ..text import split_identifier
from .build import is_level_actor_package
from .store import BM25_B, BM25_K1, Graph, Node

GENERIC_CLASSES = frozenset({"Object", "Interface", "Field", "Struct", "Class"})
MAX_ACTOR_COMPONENTS = 6  # what one actor description lists, as the shared interface allows
MAX_ACTOR_USES = 6

# Placed actors saved one file per actor depend on their level, and the level depends on
# every actor it holds, so dependencies run in a circle through each level. The walk to
# referencers does not take an actor's edge to its own level: otherwise every actor in a
# level would seem to use whatever any one of them uses.
_REFERENCERS_SQL = """
    WITH RECURSIVE reach(id, depth) AS (
        SELECT ?, 0
        UNION
        SELECT e.src, reach.depth + 1
        FROM edges e JOIN reach ON e.dst = reach.id
        WHERE e.kind = 'depends_on' AND reach.depth < ?
          AND NOT EXISTS (SELECT 1 FROM edges own WHERE own.src = e.src AND own.kind = 'in_level' AND own.dst = e.dst)
    )
    SELECT id, MIN(depth) AS depth FROM reach GROUP BY id
"""
# Assets with no referencer, counted the same way: a level's own actors do not count.
_UNREFERENCED_SQL = """
    SELECT n.id FROM nodes n
    WHERE n.kind = 'asset' AND NOT EXISTS (
        SELECT 1 FROM edges e
        WHERE e.dst = n.id AND e.kind = 'depends_on'
          AND NOT EXISTS (SELECT 1 FROM edges own WHERE own.src = e.src AND own.kind = 'in_level' AND own.dst = e.dst)
    )
"""


def is_stale(node: Node) -> bool:
    """A package other assets still reference although nothing is saved there any more.

    The exporter lists every asset under the project's content roots, so a dependency on
    an unlisted package under one of them is a reference to a deleted or moved asset.
    """
    return bool(node.data.get("stale"))


def assets_named(graph: Graph, name: str) -> list[Node]:
    """Assets with this name that exist: a stale reference's target is not one of them."""
    return [node for node in graph.find_by_name("asset", name) if not is_stale(node)]


def stale_named(graph: Graph, name_or_path: str) -> list[Node]:
    """Stale reference targets a name or package path stands for (see ``is_stale``)."""
    if name_or_path.startswith("/"):
        node = graph.node("asset", name_or_path.split(".", 1)[0].rstrip("/"))
        return [node] if node is not None and is_stale(node) else []
    return [node for node in graph.find_by_name("asset", name_or_path) if is_stale(node)]


def is_folder(graph: Graph, path: str) -> bool:
    """Whether a content path is a folder the index lists project assets under.

    Case counts, as it does in the folder filters the answers apply. Packages known only
    as references (engine content, stale targets) do not make a folder: nothing could be
    listed from it.
    """
    prefix = path.split(".", 1)[0].rstrip("/") + "/"
    if prefix.count("/") < 3:
        return False  # "/Game/" alone is the whole project, not a folder in it
    # Every key under the folder sorts between "<folder>/" and "<folder>0" ("0" follows "/").
    rows = graph.db.execute("SELECT data FROM nodes WHERE kind = 'asset' AND key >= ? AND key < ? LIMIT 200", (prefix, prefix[:-1] + "0"))
    return any(not json.loads(row["data"] or "{}").get("external") for row in rows)


def asset_node(graph: Graph, name_or_path: str) -> Node | None:
    """An asset by package path, object path (``/Game/A/B.B``) or unique name."""
    if name_or_path.startswith("/"):
        return graph.node("asset", name_or_path.split(".", 1)[0].rstrip("/"))
    matches = assets_named(graph, name_or_path) or graph.find_by_name("asset", name_or_path)
    return matches[0] if len(matches) == 1 else None


def object_path(node: Node) -> str:
    """The soft object path tools expect in ``refPath`` (``/Game/A/B.B``)."""
    return f"{node.key}.{node.name}"


def class_ancestors(graph: Graph, class_name: str, max_depth: int = 12) -> list[tuple[str, int]]:
    """``[(ancestor class, distance)]`` nearest first, including the class itself at 0."""
    node = graph.node("class", class_name)
    if node is None:
        return [(class_name, 0)] if class_name else []
    reach = graph.closure([node.id], ["is_a"], "out", max_depth)
    nodes = graph.nodes_by_ids(reach)
    return sorted(((nodes[node_id].key, depth) for node_id, depth in reach.items() if nodes[node_id].kind == "class"), key=lambda item: item[1])


def class_descendants(graph: Graph, class_name: str, max_depth: int = 12) -> list[str]:
    node = graph.node("class", class_name)
    if node is None:
        return [class_name] if class_name else []
    reach = graph.closure([node.id], ["is_a"], "in", max_depth)
    nodes = graph.nodes_by_ids(reach)
    return [nodes[node_id].key for node_id in reach if nodes[node_id].kind == "class"]


def asset_class_chain(graph: Graph, asset: Node) -> list[tuple[str, int, str]]:
    """Classes an asset can stand in for: ``[(class, distance, how)]``.

    ``how`` is ``"is"`` when the asset object itself is of that class (a Blueprint asset
    is a ``Blueprint``), and ``"class"`` when the class is one the Blueprint generates
    or derives from (``BP_Enemy`` can be passed where a ``class<Actor>`` is expected).
    """
    chain: dict[tuple[str, str], int] = {}
    own = str(asset.data.get("class") or "")
    for name, depth in class_ancestors(graph, own):
        chain[(name, "is")] = depth
    for edge_kind, target, _weight in graph.out_edges(asset.id, ["child_of"]):
        parent = graph.node_by_id(target)
        if parent is None:
            continue
        if parent.kind == "class":
            for name, depth in class_ancestors(graph, parent.key):
                key = (name, "class")
                chain[key] = min(chain.get(key, 99), depth + 1)
        elif parent.kind == "asset":
            for name, depth, how in asset_class_chain(graph, parent):
                if how == "class":
                    key = (name, "class")
                    chain[key] = min(chain.get(key, 99), depth + 1)
    return sorted(((name, depth, how) for (name, how), depth in chain.items()), key=lambda item: (item[1], item[0]))


def referencers(graph: Graph, asset: Node, depth: int = 1) -> list[tuple[Node, int]]:
    """Assets and placed actors that depend on ``asset``, with their distance.

    A level is reached through the actors placed in it; the level's other actors are not
    (see ``_REFERENCERS_SQL``).
    """
    reach = {int(row["id"]): int(row["depth"]) for row in graph.db.execute(_REFERENCERS_SQL, (asset.id, depth))}
    nodes = graph.nodes_by_ids(reach)
    out = [(nodes[node_id], hops) for node_id, hops in reach.items() if node_id != asset.id and node_id in nodes]
    return sorted(out, key=lambda item: (item[1], item[0].key))


def dependencies(graph: Graph, asset: Node, depth: int = 1) -> list[tuple[Node, int]]:
    reach = graph.closure([asset.id], ["depends_on"], "out", depth)
    nodes = graph.nodes_by_ids(reach)
    out = [(nodes[node_id], hops) for node_id, hops in reach.items() if node_id != asset.id]
    return sorted(out, key=lambda item: (item[1], item[0].key))


def assets_of_class(graph: Graph, class_name: str, include_subclasses: bool = True, folder: str = "") -> list[Node]:
    names = class_descendants(graph, class_name) if include_subclasses else [class_name]
    if class_name not in names:
        names.append(class_name)
    found: dict[int, Node] = {}
    for name in names:
        class_node = graph.node("class", name)
        if class_node is None:
            continue
        sources = [source for _kind, source, _weight in graph.in_edges(class_node.id, ["is_a"])]
        for node in graph.nodes_by_ids(sources).values():
            if node.kind == "asset" and not node.data.get("external") and (not folder or node.key.startswith(folder)):
                found[node.id] = node
    return sorted(found.values(), key=lambda node: node.key)


def blueprint_children(graph: Graph, class_or_asset: Node) -> list[Node]:
    """Blueprint assets deriving from a class or from another Blueprint, at any depth.

    For a class the walk starts at the class and its subclasses, never at the assets that
    are instances of them: a material is a MaterialInterface, but it does not derive from
    one the way a Blueprint does.
    """
    starts = [class_or_asset.id]
    if class_or_asset.kind == "class":
        subclasses = graph.nodes_by_ids(graph.closure([class_or_asset.id], ["is_a"], "in", 12))
        starts = [node_id for node_id, node in subclasses.items() if node.kind == "class"]
    reach = graph.closure(starts, ["child_of"], "in", 12)
    children = graph.nodes_by_ids(node_id for node_id, hops in reach.items() if hops > 0)
    return sorted((node for node in children.values() if node.kind == "asset"), key=lambda node: node.key)


def blueprint_parents(graph: Graph, asset: Node, max_depth: int = 12) -> list[Node]:
    """What a Blueprint derives from, nearest first: parent Blueprints, then classes.

    Each step follows the ``ParentClass`` tag (an edge of weight 1). The weaker
    ``NativeParentClass`` shortcut (weight 0.5) is taken only when it is the only parent
    known, so a Blueprint's own Blueprint parent is never skipped. Empty for an asset
    that is not a Blueprint.
    """
    chain: list[Node] = []
    seen = {asset.id}
    current = asset
    while len(chain) < max_depth:
        edges = sorted(graph.out_edges(current.id, ["child_of"]), key=lambda edge: (-edge[2], edge[1]))
        parent = graph.node_by_id(edges[0][1]) if edges else None
        if parent is None or parent.id in seen:
            break
        chain.append(parent)
        seen.add(parent.id)
        if parent.kind == "class":
            for name, _distance in class_ancestors(graph, parent.key)[1:]:
                node = graph.node("class", name)
                if node is not None and node.id not in seen and len(chain) < max_depth:
                    chain.append(node)
                    seen.add(node.id)
            break
        current = parent
    return chain


def level_contents(graph: Graph, world: Node) -> Counter[str]:
    """Actor classes placed in a level (levels saved one file per actor)."""
    sources = [source for _kind, source, _weight in graph.in_edges(world.id, ["in_level"])]
    return Counter(str(node.data.get("class") or "?") for node in graph.nodes_by_ids(sources).values())


def actor_levels(graph: Graph, actors: Iterable[Node]) -> dict[int, Node]:
    """The level each placed actor is in, by actor id; actors whose level is not indexed are left out."""
    ids = [node.id for node in actors]
    level_of: dict[int, int] = {}
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        marks = ",".join("?" * len(chunk))
        for row in graph.db.execute(f"SELECT src, dst FROM edges WHERE kind = 'in_level' AND src IN ({marks})", chunk):
            level_of[int(row["src"])] = int(row["dst"])
    levels = graph.nodes_by_ids(level_of.values())
    return {actor: levels[level] for actor, level in level_of.items() if level in levels}


def is_primary_asset(node: Node) -> bool:
    """Levels and other primary assets: project settings and the asset manager load them by
    name, so having no referencer does not make one unused."""
    primary_type = (node.data.get("tags") or {}).get("PrimaryAssetType")
    return node.data.get("class") == "World" or bool(primary_type and primary_type != "None")


def unused_assets(graph: Graph, class_name: str = "", folder: str = "", include_primary: bool = False) -> list[Node]:
    """Indexed assets nothing else in the index depends on.

    Primary assets are left out unless ``include_primary`` is set (so a caller can say how
    many were left out). One query finds every asset without a referencer, however large
    the project.
    """
    unreferenced = graph.nodes_by_ids(int(row["id"]) for row in graph.db.execute(_UNREFERENCED_SQL))
    of_class = {node.id for node in assets_of_class(graph, class_name, folder=folder)} if class_name else None
    out = [
        node
        for node in unreferenced.values()
        if not node.data.get("external")
        and (include_primary or not is_primary_asset(node))
        and (not folder or node.key.startswith(folder))
        and (of_class is None or node.id in of_class)
    ]
    return sorted(out, key=lambda node: node.key)


def class_counts(graph: Graph, folder: str = "") -> Counter[str]:
    return Counter(
        str(node.data.get("class") or "?")
        for node in graph.nodes("asset")
        if not node.data.get("external") and (not folder or node.key.startswith(folder))
    )


def tools_for_classes(
    graph: Graph,
    classes: Iterable[tuple[str, float]],
    edge_kinds: Iterable[str] = ("takes",),
) -> dict[int, tuple[float, str]]:
    """Tools with a parameter of one of the given classes.

    ``classes`` is ``[(class name, weight)]``; the result maps tool id to the best
    ``(weight * edge weight, class name)`` that reached it.
    """
    edge_kinds = list(edge_kinds)
    best: dict[int, tuple[float, str]] = {}
    for class_name, weight in classes:
        node = graph.node("class", class_name)
        if node is None:
            continue
        for _kind, tool_id, edge_weight in graph.in_edges(node.id, edge_kinds):
            score = weight * edge_weight
            if score > best.get(tool_id, (0.0, ""))[0]:
                best[tool_id] = (score, class_name)
    return best


def producers_for(graph: Graph, target_id: int, toolset: str = "") -> list[Node]:
    """Tools that return the given class or handle type, same-toolset ones first."""
    sources = [source for _kind, source, _weight in graph.in_edges(target_id, ["returns"])]
    tools = [node for node in graph.nodes_by_ids(sources).values() if node.kind == "tool"]
    return sorted(tools, key=lambda node: (node.data.get("toolset") != toolset, node.data.get("access") != "read", node.key))


# -- ranking support ---------------------------------------------------------------------


def bm25_contributions(graph: Graph, scope: str, weights: dict[str, float], limit: int = 200) -> list[tuple[int, float, dict[str, float]]]:
    """``[(node id, score, {term: its share of the score})]``, best first.

    The same BM25 as ``Graph.search``, kept apart per term, so a caller can weigh a match by
    where in the document the word stands (in a tool's name, or only in an example value).
    """
    weights = {term: weight for term, weight in weights.items() if weight > 0}
    if not weights:
        return []
    count, average = graph.scope_stats(scope)
    if count == 0:
        return []
    marks = ",".join("?" * len(weights))
    postings: dict[str, list[tuple[int, float]]] = {}
    for row in graph.db.execute(f"SELECT term, node, tf FROM terms WHERE scope = ? AND term IN ({marks})", [scope, *weights]):
        postings.setdefault(row["term"], []).append((int(row["node"]), float(row["tf"])))
    if not postings:
        return []
    lengths: dict[int, float] = {}
    ids = list({node for entries in postings.values() for node, _tf in entries})
    for start in range(0, len(ids), 500):
        chunk = ids[start:start + 500]
        for row in graph.db.execute(f"SELECT node, length FROM docs WHERE scope = ? AND node IN ({','.join('?' * len(chunk))})", [scope, *chunk]):
            lengths[int(row["node"])] = float(row["length"])
    parts: dict[int, dict[str, float]] = {}
    for term, entries in postings.items():
        idf = math.log(1.0 + (count - len(entries) + 0.5) / (len(entries) + 0.5))
        weight = weights[term]
        for node, tf in entries:
            norm = BM25_K1 * (1.0 - BM25_B + BM25_B * lengths.get(node, average) / (average or 1.0))
            parts.setdefault(node, {})[term] = weight * idf * tf * (BM25_K1 + 1.0) / (tf + norm)
    ranked = sorted(((node, sum(shares.values()), shares) for node, shares in parts.items()), key=lambda item: (-item[1], item[0]))
    return ranked[:limit] if limit else ranked


# -- actors and classes named in a request ---------------------------------------------


def actors_labeled(graph: Graph, label: str) -> list[Node]:
    """Placed actors whose outliner label is ``label`` (ignoring case and separators).

    Only an index that records labels and object paths can say (see the snapshot's actor
    data); an older one holds neither, and nothing is found.
    """
    return [node for node in graph.find_by_name("actor", label) if node.data.get("path") and node.data.get("label")]


def actor_description(graph: Graph, actor: Node) -> dict[str, Any]:
    """An indexed actor in the shape a live resolver returns (see ``Router.route``).

    The index records no components, so that list is empty; ``uses`` are the assets the
    actor's package depends on, ``level`` the level it is placed in.
    """
    uses: list[str] = []
    for _kind, target, _weight in graph.out_edges(actor.id, ["depends_on"]):
        node = graph.node_by_id(target)
        if node is not None and node.kind == "asset" and not is_stale(node):
            uses.append(object_path(node))
    levels = [graph.node_by_id(target) for _kind, target, _weight in graph.out_edges(actor.id, ["in_level"])]
    return {
        "kind": "actor",
        "label": str(actor.data.get("label") or actor.name),
        "class": str(actor.data.get("class") or ""),
        "path": str(actor.data.get("path") or ""),
        "components": [],
        "uses": sorted(uses)[:MAX_ACTOR_USES],
        "level": next((level.key for level in levels if level is not None), ""),
    }


def native_class_names(graph: Graph) -> list[tuple[tuple[str, ...], str, str]]:
    """``[(name parts, class, class path)]`` for the classes the index has a script path for.

    The parts are the class name split at its capitals ("PointLight" -> point, light), the
    form in which a request names a class in words.
    """
    out = []
    for row in graph.db.execute("SELECT key, data FROM nodes WHERE kind = 'class'"):
        data = json.loads(row["data"] or "{}")
        path = str(data.get("path") or "")
        if not path.startswith("/Script/"):
            continue
        parts = tuple(split_identifier(row["key"]))
        if parts:
            out.append((parts, str(row["key"]), path))
    return out


def placed_asset_classes(graph: Graph) -> frozenset[str]:
    """Classes of the assets placed actors use directly (static meshes, Blueprints...): the
    kinds of asset a level places actors from, in this project."""
    rows = graph.db.execute(
        "SELECT DISTINCT a.data AS data FROM edges e JOIN nodes p ON p.id = e.src JOIN nodes a ON a.id = e.dst "
        "WHERE e.kind = 'depends_on' AND p.kind = 'actor' AND a.kind = 'asset'"
    )
    return frozenset(str(json.loads(row["data"] or "{}").get("class") or "") for row in rows) - {""}


def is_subclass(graph: Graph, class_name: str, ancestor: str) -> bool:
    """Whether ``class_name`` is ``ancestor`` or derives from it, as far as the index knows."""
    return any(name == ancestor for name, _depth in class_ancestors(graph, class_name))
