"""Builds the knowledge graph from a tool catalog, an asset listing and the lexicon.

Everything here is derived mechanically from what the engine reports about itself:

* ``has_tool``, ``takes``, ``takes_class`` and ``returns`` edges come from tool schemas.
  A parameter typed ``ref<MaterialInstanceConstant>`` is a statement that the tool
  operates on material instances; no description has to say so.
* ``mentions`` edges come from tool descriptions that name another tool.
* ``is_a``, ``child_of``, ``depends_on`` and ``in_level`` edges come from the asset
  registry and the class hierarchy.
* ``in_domain`` edges come from the lexicon, and are the only hand-written knowledge.

Two parts of a snapshot are optional, and a graph built without them is read the same way:

* ``native_classes``: the native classes that derive from Actor or ActorComponent, each a
  ``class`` node with ``{"path": "/Script/<Module>.<Name>", "native": true}`` and an
  ``is_a`` edge to its parent. A request can then name a class to place or attach.
* ``level_actors``: the actors of the level that was open during the export. Each one's
  ``actor`` node gets ``label`` (as the editor's outliner shows it), ``path`` (the object
  path tools take in a refPath) and ``class`` in its data, and its name is the label, so a
  name lookup finds the actor by the name a person sees.
"""

from __future__ import annotations

import os
import re
import tempfile
import time
from typing import Any, Iterable

from ..catalog import Catalog, Tool
from ..lexicon import Lexicon
from ..signature import CLASS_MARKER, TypeNode
from ..text import module_of_class, short_class_name, split_identifier, stem, terms
from .store import Graph, Node

OWN_TOOLSET = "unrealcli.Router"
OWN_META_TOOLS = ("route", "find_tools", "refresh")
# What this build code stores. The editor plugin keys its cached index on it, so an update
# that stores more (2: native classes) rebuilds a cache the old code wrote. Graphs that
# lack the newer parts are still read correctly: only the schema version decides that.
BUILD_VERSION = 2
MAX_LABEL_CHARS = 256  # an outliner label longer than this is no name a request would use

SCOPE_TOOL = "tool"
SCOPE_TOOLSET = "toolset"
SCOPE_ASSET = "asset"
SCOPE_SKILL = "skill"

# Field weights for the tool documents (a simple BM25F: weighted term frequencies).
W_NAME = 3.0
W_TOOLSET_NAME = 1.0
W_DESCRIPTION = 1.0
W_PARAM_NAME = 1.0
W_PARAM_DESCRIPTION = 0.3
W_CLASS = 1.5
W_TOOLSET_DESCRIPTION = 0.25
TF_CAP = 4.0

# Words that appear in toolset names as packaging, not meaning.
_NAME_NOISE = frozenset(
    stem(word) for word in "toolset toolsets tools tool editor subsystem library extensions helpers function module".split()
)

_IDENTIFIER_RE = re.compile(r"\b(?:[A-Z][a-z0-9]+){2,}\b|\b[a-z]+(?:_[a-z0-9]+)+\b")


def _add_terms(bag: dict[str, float], text: str, weight: float) -> None:
    for term in terms(text):
        bag[term] = min(TF_CAP * max(weight, 1.0), bag.get(term, 0.0) + weight)


def _add_identifier(bag: dict[str, float], identifier: str, weight: float, drop_noise: bool = False) -> None:
    for part in split_identifier(identifier):
        term = stem(part)
        if drop_noise and term in _NAME_NOISE:
            continue
        bag[term] = min(TF_CAP * max(weight, 1.0), bag.get(term, 0.0) + weight)


class _SchemaFacts:
    """References found in one tool's schemas."""

    def __init__(self) -> None:
        self.takes: dict[str, float] = {}  # class path -> weight
        self.takes_class: dict[str, float] = {}  # class<T> parameters
        self.returns: dict[str, float] = {}
        self.returns_class: dict[str, float] = {}
        self.takes_types: dict[str, float] = {}  # handle struct name -> weight
        self.returns_types: dict[str, float] = {}

    @staticmethod
    def _is_handle(node: TypeNode) -> bool:
        """A struct that carries a reference or a GUID, so it cannot be typed by hand."""
        stack = [node]
        while stack:
            current = stack.pop()
            if current.kind in ("ref", "class"):
                return True
            if current.constraints.get("pattern"):
                return True
            stack.extend(item.type for item in current.fields)
            if current.items is not None:
                stack.append(current.items)
            stack.extend(current.options)
        return False

    def scan(self, node: TypeNode, weight: float, output: bool) -> None:
        if node.kind == "ref":
            target = self.returns if output else self.takes
            target[node.title] = max(target.get(node.title, 0.0), weight)
            return
        if node.kind == "class":
            target = self.returns_class if output else self.takes_class
            title = node.title[len(CLASS_MARKER):] if node.title.startswith(CLASS_MARKER) else node.title
            target[title] = max(target.get(title, 0.0), weight)
            return
        if node.kind == "struct" and node.title and self._is_handle(node):
            target = self.returns_types if output else self.takes_types
            target[node.title] = max(target.get(node.title, 0.0), weight)
        for item in node.fields:
            self.scan(item.type, weight * 0.6, output)
        if node.items is not None:
            self.scan(node.items, weight, output)
        for option in node.options:
            self.scan(option, weight * 0.8, output)


def schema_facts(tool: Tool) -> _SchemaFacts:
    facts = _SchemaFacts()
    params = TypeNode.parse(tool.input_schema or {})
    for item in params.fields:
        facts.scan(item.type, 1.0 if item.required else 0.7, output=False)
    if tool.output_schema:
        facts.scan(TypeNode.parse(tool.output_schema), 1.0, output=True)
    return facts


def _class_node(graph: Graph, class_path: str, lexicon: Lexicon | None) -> int:
    name = short_class_name(class_path)
    existing = graph.node("class", name)
    if existing is not None:
        if class_path.startswith("/") and not existing.data.get("path"):
            graph.add_node("class", name, name, {**existing.data, "path": class_path, "module": module_of_class(class_path)})
        return existing.id
    data: dict[str, Any] = {}
    if class_path.startswith("/"):
        data = {"path": class_path, "module": module_of_class(class_path)}
    node_id = graph.add_node("class", name, name, data)
    if lexicon is not None:
        for domain_id in lexicon.domains_for_class(name):
            graph.add_edge(node_id, "in_domain", _domain_node(graph, lexicon, domain_id))
    return node_id


def _domain_node(graph: Graph, lexicon: Lexicon, domain_id: str) -> int:
    domain = lexicon.domains.get(domain_id)
    return graph.ensure_node("domain", domain_id, domain_id, {"label": domain.label if domain else domain_id})


def build_catalog(graph: Graph, catalog: Catalog, lexicon: Lexicon | None = None) -> dict[str, int]:
    """Add toolsets and tools, with their schema-derived edges and search documents."""
    lexicon = lexicon or Lexicon.empty()
    for domain_id in lexicon.domains:
        _domain_node(graph, lexicon, domain_id)

    tool_ids: dict[str, int] = {}
    unreadable: list[str] = []  # tools whose schema could not be read
    by_short: dict[str, list[str]] = {}
    # Clone groups: tools that are the same function exposed by two toolsets.
    clone_of: dict[str, str] = {}
    first_with_key: dict[str, str] = {}
    for tool in catalog.tools.values():
        key = tool.equivalence_key
        clone_of[tool.name] = first_with_key.setdefault(key, tool.name)
    for toolset in catalog.toolsets.values():
        toolset_id = graph.add_node(
            "toolset",
            toolset.name,
            toolset.name,
            {"description": toolset.description, "provider": toolset.provider, "tools": len(toolset.tools), "version": toolset.version},
        )
        for domain_id in lexicon.domains_for_toolset(toolset.name):
            graph.add_edge(toolset_id, "in_domain", _domain_node(graph, lexicon, domain_id))

        toolset_bag: dict[str, float] = {}
        _add_identifier(toolset_bag, toolset.name, W_NAME, drop_noise=True)
        _add_terms(toolset_bag, toolset.description, W_DESCRIPTION)

        for tool in toolset.tools:
            try:
                facts = schema_facts(tool)
            except Exception:  # noqa: BLE001
                # One plugin's malformed schema must not take the whole index down: the
                # tool is still stored and searchable by its text, without schema edges.
                facts = _SchemaFacts()
                unreadable.append(tool.name)
            verb = lexicon.tool_verb_class(tool.short_name)
            tool_id = graph.add_node(
                "tool",
                tool.name,
                tool.short_name,
                {
                    "toolset": toolset.name,
                    "short": tool.short_name,
                    "description": tool.description,
                    "access": tool.access,
                    "provider": tool.provider,
                    "verb": verb or "",
                    "input": tool.input_schema,
                    "output": tool.output_schema,
                    "call_chars": tool.call_chars,
                    "describe_chars": tool.describe_chars,
                    "clone_of": clone_of[tool.name],
                },
            )
            tool_ids[tool.name] = tool_id
            by_short.setdefault(tool.short_name, []).append(tool.name)
            graph.add_edge(toolset_id, "has_tool", tool_id)

            bag: dict[str, float] = {}
            _add_identifier(bag, tool.short_name, W_NAME)
            _add_identifier(bag, toolset.name, W_TOOLSET_NAME, drop_noise=True)
            _add_terms(bag, tool.description, W_DESCRIPTION)
            _add_terms(bag, toolset.description, W_TOOLSET_DESCRIPTION)
            for param_name, param_schema in tool.params.items():
                _add_identifier(bag, param_name, W_PARAM_NAME)
                if isinstance(param_schema, dict):
                    _add_terms(bag, str(param_schema.get("description") or ""), W_PARAM_DESCRIPTION)

            for edge_kind, table, weight_scale in (
                ("takes", facts.takes, 1.0),
                ("takes_class", facts.takes_class, 1.0),
                ("returns", facts.returns, 1.0),
                ("returns", facts.returns_class, 0.6),
            ):
                for class_path, weight in table.items():
                    class_id = _class_node(graph, class_path, lexicon)
                    graph.add_edge(tool_id, edge_kind, class_id, weight * weight_scale)
                    if edge_kind != "returns":
                        _add_identifier(bag, short_class_name(class_path), W_CLASS * weight)
            for edge_kind, table in (("takes", facts.takes_types), ("returns", facts.returns_types)):
                for type_name, weight in table.items():
                    type_id = graph.ensure_node("type", short_class_name(type_name), short_class_name(type_name), {"title": type_name})
                    graph.add_edge(tool_id, edge_kind, type_id, weight)

            graph.index_terms(SCOPE_TOOL, tool_id, bag)
            _add_identifier(toolset_bag, tool.short_name, 0.5)
            _add_terms(toolset_bag, tool.description, 0.15)
        graph.index_terms(SCOPE_TOOLSET, toolset_id, toolset_bag)

    # "Use FindNodes first" style cross-references between tools.
    mentions = 0
    for tool in catalog.tools.values():
        source_id = tool_ids[tool.name]
        seen: set[str] = set()
        for identifier in _IDENTIFIER_RE.findall(tool.description or ""):
            if identifier == tool.short_name or identifier in seen:
                continue
            seen.add(identifier)
            candidates = by_short.get(identifier) or []
            same_toolset = [name for name in candidates if catalog.tools[name].toolset == tool.toolset]
            target = same_toolset[0] if same_toolset else (candidates[0] if len(candidates) == 1 else None)
            if target and target != tool.name:
                graph.add_edge(source_id, "mentions", tool_ids[target], 1.0)
                mentions += 1

    clones = sum(1 for name, first in clone_of.items() if name != first)
    graph.set_meta("catalog", {"toolsets": len(catalog.toolsets), "tools": len(catalog.tools), "clones": clones, "unreadable_schemas": unreadable[:50]})
    return {"toolsets": len(catalog.toolsets), "tools": len(catalog.tools), "mentions": mentions, "clones": clones, "unreadable_schemas": len(unreadable)}


def build_class_hierarchy(graph: Graph, class_parents: dict[str, list[str]], lexicon: Lexicon | None = None) -> int:
    """Add ``is_a`` edges from ``{class: [parent, grandparent, ...]}`` (nearest first)."""
    edges = 0
    for class_name, parents in (class_parents or {}).items():
        chain = [class_name, *parents]
        for child, parent in zip(chain, chain[1:]):
            graph.add_edge(_class_node(graph, child, lexicon), "is_a", _class_node(graph, parent, lexicon))
            edges += 1
    return edges


def _parse_class_tag(value: str) -> str:
    """``/Script/CoreUObject.Class'/Script/Engine.AnimInstance'`` -> ``/Script/Engine.AnimInstance``."""
    if "'" in value:
        inner = value.split("'", 2)
        if len(inner) >= 2:
            return inner[1]
    return value


_EXTERNAL_MARKERS = ("__ExternalActors__", "__ExternalObjects__")


def is_level_actor_package(package: str) -> bool:
    return any(f"/{marker}/" in package for marker in _EXTERNAL_MARKERS)


def _content_root(package: str) -> str:
    """``/Game`` for ``/Game/Maps/Arena``: the mount point a package lives under."""
    parts = package.split("/", 2)
    return "/" + parts[1] if len(parts) > 2 and not parts[0] else ""


def _level_of_actor_package(package: str, world_packages: set[str]) -> str | None:
    """The level that owns a one-file-per-actor package.

    ``/Game/__ExternalActors__/Maps/Arena/3/AB/XYZ`` belongs to ``/Game/Maps/Arena``: the
    engine mirrors the level's path under the marker folder of the same content root.
    """
    parts = package.split("/")
    if len(parts) < 4 or parts[2] not in _EXTERNAL_MARKERS:
        return None
    mirrored = ["", parts[1], *parts[3:]]
    # The longest folder prefix that is a level wins (/Game/Maps/Arena_Night over
    # /Game/Maps/Arena). Walking up the actor's own folders is a few set lookups, where
    # trying every level for every actor grew with levels times actors.
    for end in range(len(mirrored) - 1, 1, -1):
        candidate = "/".join(mirrored[:end])
        if candidate in world_packages:
            return candidate
    return None


def build_assets(
    graph: Graph,
    assets: Iterable[dict[str, Any]],
    class_parents: dict[str, list[str]] | None = None,
    lexicon: Lexicon | None = None,
) -> dict[str, int]:
    """Add project assets: their classes, Blueprint parents and package dependencies.

    Each asset is ``{"package", "name", "class", "deps": [...], "tags": {...}}`` as the
    exporter writes it. Level actors saved one-file-per-actor are stored as ``actor``
    nodes linked to their level, so they do not crowd asset searches.
    """
    lexicon = lexicon or Lexicon.empty()
    rows = [row for row in assets if isinstance(row, dict) and row.get("package")]
    world_packages = {str(row["package"]) for row in rows if row.get("class") == "World"}
    ids: dict[str, int] = {}

    for row in rows:
        package = str(row["package"])
        kind = "actor" if is_level_actor_package(package) else "asset"
        tags = row.get("tags") or {}
        modules = sorted({dep[len("/Script/"):] for dep in row.get("deps") or [] if dep.startswith("/Script/")})
        node_id = graph.add_node(kind, package, str(row.get("name") or package.rsplit("/", 1)[-1]), {
            "class": row.get("class") or "",
            "tags": {key: value for key, value in tags.items() if key in ("BlueprintType", "PrimaryAssetType")},
            "modules": modules,
        })
        ids[package] = node_id
        class_name = str(row.get("class") or "")
        if class_name:
            graph.add_edge(node_id, "is_a", _class_node(graph, class_name, lexicon))
        if kind == "asset":
            bag: dict[str, float] = {}
            _add_identifier(bag, str(row.get("name") or ""), 3.0)
            for folder in package.split("/")[2:-1]:
                _add_identifier(bag, folder, 1.0)
            if class_name:
                _add_identifier(bag, class_name, 1.0)
            graph.index_terms(SCOPE_ASSET, node_id, bag)

    # The exporter lists every asset under each content root it visits. A dependency on an
    # unlisted package under one of those roots therefore points at nothing: the asset was
    # deleted, moved or never saved, and the reference to it is stale.
    listed_roots = {_content_root(package).casefold() for package in ids} - {""}
    # Unreal compares package names without regard to case, and a reference can spell a
    # package differently from the file that holds it: look packages up the same way.
    folded = {package.casefold(): node_id for package, node_id in ids.items()}
    stale: set[str] = set()
    dependency_edges = 0
    for row in rows:
        package = str(row["package"])
        node_id = ids[package]
        tags = row.get("tags") or {}
        parent = _parse_class_tag(str(tags.get("ParentClass") or ""))
        if parent.startswith("/Script/"):
            graph.add_edge(node_id, "child_of", _class_node(graph, parent, lexicon))
        elif parent.startswith("/"):
            parent_package = parent.rsplit(".", 1)[0]
            parent_id = folded.get(parent_package.casefold())
            if parent_id is not None:
                graph.add_edge(node_id, "child_of", parent_id)
        native = _parse_class_tag(str(tags.get("NativeParentClass") or ""))
        if native.startswith("/Script/") and native != parent:
            graph.add_edge(node_id, "child_of", _class_node(graph, native, lexicon), 0.5)
        targets: set[int] = set()
        for dep in row.get("deps") or []:
            dep = str(dep)
            if dep.startswith("/Script/") or dep.casefold() == package.casefold():
                continue
            dep_id = folded.get(dep.casefold())
            if dep_id is None:
                # Not in the listing: keep a stub so "what uses /Engine/..." still has
                # something to hang edges on. Outside the listed roots it is engine or
                # plugin content; under one of them nothing is saved at that path.
                stub: dict[str, Any] = {"class": "", "external": True}
                if _content_root(dep).casefold() in listed_roots:
                    stub["stale"] = True
                    stale.add(dep)
                dep_id = graph.ensure_node("asset", dep, dep.rsplit("/", 1)[-1], stub)
                folded[dep.casefold()] = dep_id
            if dep_id not in targets:
                targets.add(dep_id)
                graph.add_edge(node_id, "depends_on", dep_id)
                dependency_edges += 1
        if is_level_actor_package(package):
            level = _level_of_actor_package(package, world_packages)
            if level is not None:
                graph.add_edge(node_id, "in_level", ids[level])

    hierarchy_edges = build_class_hierarchy(graph, class_parents or {}, lexicon)
    counts = {
        "assets": sum(1 for row in rows if not is_level_actor_package(str(row["package"]))),
        "actors": sum(1 for row in rows if is_level_actor_package(str(row["package"]))),
        "dependencies": dependency_edges,
        "class_edges": hierarchy_edges,
        "stale_targets": len(stale),
    }
    graph.set_meta("assets", counts)
    return counts


def build_native_classes(graph: Graph, classes: dict[str, Any] | None, lexicon: Lexicon | None = None) -> int:
    """Add native classes: ``{class: {"parent": class, "path": "/Script/..."}}``.

    Each becomes (or updates) a ``class`` node whose data holds its script path and
    ``"native": true``, with an ``is_a`` edge to its parent. Entries that are not shaped
    like that, or whose path is not a script path, are skipped. Returns the count added.
    """
    added = 0
    for name, info in (classes or {}).items():
        if not isinstance(info, dict):
            continue
        name = str(name)
        path = str(info.get("path") or "")
        if not name or not path.startswith("/Script/") or short_class_name(path) != name:
            continue
        node_id = _class_node(graph, path, lexicon)
        node = graph.node_by_id(node_id)
        if node is not None and not node.data.get("native"):
            graph.add_node("class", node.key, node.name, {**node.data, "path": path, "module": module_of_class(path), "native": True})
        parent = str(info.get("parent") or "")
        if parent and parent != name:
            graph.add_edge(node_id, "is_a", _class_node(graph, parent, lexicon))
        added += 1
    graph.set_meta("native_classes", added)
    return added


def _object_name(path: str) -> str:
    """``StaticMeshActor_3`` for ``/Game/Maps/Arena.Arena:PersistentLevel.StaticMeshActor_3``."""
    inner = path.split(":", 1)[1] if ":" in path else path
    return inner.rsplit(".", 1)[-1]


def build_level_actors(graph: Graph, level_actors: dict[str, Any] | None, lexicon: Lexicon | None = None) -> dict[str, int]:
    """Give the open level's actors their outliner labels, object paths and classes.

    ``level_actors`` is ``{"level": package, "actors": [{"label", "class", "path",
    "package"}]}`` as the exporter writes it. An actor the asset listing already holds (a
    level saved one file per actor) is found by its package, else by its object name among
    the level's actors; its node keeps its key and edges, takes the label as its name and
    the three facts in its data. An actor the listing does not hold (a level saved in one
    file) gets a node of its own, keyed by its object path, with an ``in_level`` edge.
    Nothing is added for a level the graph does not hold.
    """
    counts = {"labeled": 0, "added": 0}
    if not isinstance(level_actors, dict) or not level_actors:
        return counts  # no level was open, or the snapshot predates the field
    # An actor's level is the package its object path starts with: the open level, or a
    # sublevel streamed into it. Each level's actors are matched once, when first needed.
    levels: dict[str, tuple[Node, dict[str, Node], dict[str, Node]] | None] = {}

    def level_of(package: str) -> tuple[Node, dict[str, Node], dict[str, Node]] | None:
        key = package.casefold()
        if key not in levels:
            found = graph.node("asset", package)
            if found is None:
                folded = graph.db.execute("SELECT key FROM nodes WHERE kind = 'asset' AND key = ? COLLATE NOCASE LIMIT 1", (package,)).fetchone()
                found = graph.node("asset", folded["key"]) if folded else None
            if found is None or found.data.get("external"):
                levels[key] = None
            else:
                placed = [node for node in graph.nodes_by_ids(source for _kind, source, _w in graph.in_edges(found.id, ["in_level"])).values() if node.kind == "actor"]
                levels[key] = (found, {node.key.casefold(): node for node in placed}, {node.name.casefold(): node for node in placed})
        return levels[key]

    for row in level_actors.get("actors") or []:
        if not isinstance(row, dict):
            continue
        label = str(row.get("label") or "").strip()
        path = str(row.get("path") or "")
        class_name = str(row.get("class") or "")
        if not label or len(label) > MAX_LABEL_CHARS or not path.startswith("/") or ":" not in path:
            continue  # no label to find it by, or not an object path inside a level
        home = level_of(path.split(".", 1)[0])
        if home is None:
            continue  # a level the graph does not hold (unsaved, or outside the listed roots)
        level_node, by_package, by_name = home
        facts = {"label": label, "path": path, "class": class_name}
        node = by_package.get(str(row.get("package") or "").casefold()) or by_name.get(_object_name(path).casefold())
        if node is not None:
            graph.add_node("actor", node.key, label, {**node.data, **facts})
            counts["labeled"] += 1
            continue
        node_id = graph.add_node("actor", path, label, facts)
        graph.add_edge(node_id, "in_level", level_node.id)
        if class_name:
            graph.add_edge(node_id, "is_a", _class_node(graph, class_name, lexicon))
        counts["added"] += 1
    graph.set_meta("level_actors", {"level": str(level_actors.get("level") or ""), **counts})
    return counts


def build_skills(graph: Graph, skills: dict[str, str]) -> int:
    """Add agent skills (``{path: description}``) so the router can point at a relevant one."""
    for path, description in (skills or {}).items():
        node_id = graph.add_node("skill", path, path.rsplit("/", 1)[-1].rsplit(".", 1)[-1], {"description": description})
        bag: dict[str, float] = {}
        _add_identifier(bag, path.rsplit("/", 1)[-1], 2.0)
        _add_terms(bag, description, 1.0)
        graph.index_terms(SCOPE_SKILL, node_id, bag)
    graph.set_meta("skills", len(skills or {}))
    return len(skills or {})


# Windows will not replace a file that another process has open. A prompt hook or
# `ucli route` holds the graph for a fraction of a second, so a short wait is enough.
REPLACE_ATTEMPTS = 25
REPLACE_DELAY = 0.1  # seconds between attempts


def replace_file(source: str, target: str, attempts: int | None = None, delay: float = REPLACE_DELAY) -> None:
    """``os.replace``, retried briefly on Windows while a reader has ``target`` open."""
    if attempts is None:
        attempts = REPLACE_ATTEMPTS if os.name == "nt" else 1  # elsewhere a refusal is a real permission problem
    for attempt in range(1, attempts + 1):
        try:
            os.replace(source, target)
            return
        except PermissionError as error:
            if attempt >= attempts:
                raise PermissionError(
                    f"could not replace {target}: another program has it open (an editor, a prompt hook or a "
                    f"database browser) or it is not writable. Close that program and build again. ({error})"
                ) from error
            time.sleep(delay)


def _remove_quietly(*paths: str) -> None:
    for path in paths:
        try:
            os.remove(path)
        except OSError:
            pass


def build_database(snapshot: dict[str, Any], db_path: str, extra_meta: dict[str, Any] | None = None) -> dict[str, Any]:
    """Build a graph file from a snapshot, swapping it in only when it is complete.

    Readers (a prompt hook, another editor) never see a half-built graph. A build that
    fails, or cannot be swapped in, leaves the old graph as it was and removes its
    temporary file. The caller must have closed its own connection to ``db_path``.
    """
    directory = os.path.dirname(os.path.abspath(db_path))
    os.makedirs(directory, exist_ok=True)
    handle, temporary = tempfile.mkstemp(prefix="graph-", suffix=".db", dir=directory)
    os.close(handle)
    os.remove(temporary)  # SQLite creates the file itself; the name only had to be unique
    try:
        graph = Graph(temporary)
        try:
            stats = build_from_snapshot(graph, snapshot)
            for key, value in (extra_meta or {}).items():
                graph.set_meta(key, value)
            stats["graph"] = graph.stats()
        finally:
            graph.close()
        replace_file(temporary, db_path)
    except BaseException:
        _remove_quietly(temporary, temporary + "-journal")
        raise
    return stats


def build_from_snapshot(graph: Graph, snapshot: dict[str, Any], lexicon: Lexicon | None = None) -> dict[str, Any]:
    """Build everything from one exporter snapshot (see ``ucli.snapshot``)."""
    lexicon = lexicon if lexicon is not None else Lexicon.load()
    catalog = Catalog.from_unreal(snapshot.get("toolsets") or [])
    # The router's own lookup tools are not things to route to: indexing them would make
    # it recommend calling itself.
    own = catalog.toolsets.get(OWN_TOOLSET)
    if own is not None:
        own.tools = [tool for tool in own.tools if tool.short_name not in OWN_META_TOOLS]
        for name in OWN_META_TOOLS:
            catalog.tools.pop(f"{OWN_TOOLSET}.{name}", None)
    stats: dict[str, Any] = {"catalog": build_catalog(graph, catalog, lexicon)}
    stats["assets"] = build_assets(graph, snapshot.get("assets") or [], snapshot.get("class_parents") or {}, lexicon)
    # Both are absent from snapshots written before they existed (version 1).
    stats["native_classes"] = build_native_classes(graph, snapshot.get("native_classes"), lexicon)
    stats["level_actors"] = build_level_actors(graph, snapshot.get("level_actors"), lexicon)
    stats["skills"] = build_skills(graph, snapshot.get("skills") or {})
    for key in ("engine_version", "project", "generated_at", "source"):
        if snapshot.get(key) is not None:
            graph.set_meta(key, snapshot[key])
    graph.set_meta("lexicon_version", lexicon.version)
    graph.commit()
    return stats
