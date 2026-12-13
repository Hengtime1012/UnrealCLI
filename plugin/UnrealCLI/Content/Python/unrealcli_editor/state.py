"""The router's state inside a running editor.

The knowledge graph is built from the live Toolset Registry the first time a tool needs
it (not at editor startup) and cached in ``<Project>/Saved/UnrealCLI/editor_graph.db``.
The cache is reused only when it was built for the same key: a hash of the registry's
schemas, the graph schema version, the version of the build code, the ``ucli`` version and
a digest of the vocabulary file. So it is rebuilt when toolsets are added or removed and
also when the plugin itself is updated. A running editor checks the key again at most
every ``RECHECK_SECONDS``.

The cache holds asset names and classes, and the native Actor and ActorComponent classes
with their parents, but no asset references: asking the registry for every asset's
dependencies is what takes time on a large project. Its meta says so
(``asset_dependencies`` is false), so graph answers that need references decline, and the
route tool answers reference questions from the live Asset Registry (see ``live``). It
holds no actors of the open level either: those change all the time, and ``live`` finds
an actor by its label when a request names one.

Assets are not part of the key, so the cache outlives asset changes, editor restarts
included: an asset moved, renamed or saved since the build is not in it. The tools make
up for that where it matters, at the moment they answer: ``route`` and ``find_tools`` check
the assets they print against the live registry (``live.confirm_assets``), and
``where_used`` and ``depends_on`` find a name the cache does not hold in the live registry.
``refresh`` rebuilds the cache, for name matching to know new assets.
"""

from __future__ import annotations

import hashlib
import json
import os
import time
from typing import Any

import unreal

import ucli
from ucli.graph import build as graph_build
from ucli.graph.build import build_database
from ucli.graph.store import SCHEMA_VERSION, Graph
from ucli.router import Router

from . import export

RECHECK_SECONDS = 120.0
CACHE_FILE = "editor_graph.db"
LEXICON_PATH = os.path.join(os.path.dirname(os.path.abspath(ucli.__file__)), "data", "lexicon.json")

_state: dict[str, Any] = {"graph": None, "router": None, "key": None, "checked": 0.0, "built": ""}


def _database_path() -> str:
    return os.path.join(export.default_output_directory(), CACHE_FILE)


def _digest(data: bytes) -> str:
    return hashlib.sha1(data).hexdigest()


def cache_key(schemas: str) -> dict[str, Any]:
    """What a cached graph must have been built from to be reused.

    The catalog alone is not enough: a plugin update can bring a new graph schema, new
    build code or a new vocabulary, and an index built by the old code would keep routing
    on its edges until the engine's catalog happened to change.
    """
    with open(LEXICON_PATH, "rb") as handle:
        lexicon = _digest(handle.read())
    return {
        "catalog": _digest(schemas.encode("utf-8")),
        "schema": SCHEMA_VERSION,
        "build": getattr(graph_build, "BUILD_VERSION", 1),
        "ucli": ucli.__version__,
        "lexicon": lexicon,
    }


def _close_quietly(graph: Graph) -> None:
    try:
        graph.close()
    except Exception:  # noqa: BLE001 - closing must not hide the error that got us here
        pass


def close() -> None:
    """Close the cached graph and forget the router; the next call opens or rebuilds it."""
    graph = _state["graph"]
    _state.update(graph=None, router=None, key=None, checked=0.0, built="")
    if graph is not None:
        _close_quietly(graph)


def _open_cache(path: str, key: dict[str, Any]) -> Graph | None:
    """The cached graph if it was built for ``key``, else None.

    A cache that is stale or cannot be read (empty, not SQLite, an older layout) is closed
    before it is rebuilt: Windows will not replace a file that is still open.
    """
    if not os.path.isfile(path):
        return None
    try:
        candidate = Graph(path, readonly=True)
    except Exception:  # noqa: BLE001 - an unreadable cache is rebuilt
        return None
    try:
        if candidate.get_meta("cache_key") == key:
            return candidate
    except Exception:  # noqa: BLE001 - an unreadable cache is rebuilt
        pass
    _close_quietly(candidate)
    return None


def _build(path: str, schemas: str, key: dict[str, Any]) -> None:
    toolsets = json.loads(schemas or "[]")
    # Names and classes only (see the module docstring). The meta records that the graph
    # has no references, so it never reports a referenced asset as unreferenced.
    assets = export.collect_assets(with_dependencies=False)
    snapshot = {
        "source": "editor-live",
        "engine_version": str(unreal.SystemLibrary.get_engine_version()),
        "generated_at": time.strftime("%Y-%m-%dT%H:%M:%S+00:00", time.gmtime()),
        "toolsets": toolsets,
        "assets": assets,
        "class_parents": export.collect_class_parents(toolsets, assets),
        # Classes a request can place or attach, with their script paths. The open level's
        # actors are not cached: they change too often, and live.resolve_names reads them.
        "native_classes": export.collect_native_classes(),
        "skills": export.collect_skills(),
    }
    build_database(snapshot, path, extra_meta={"cache_key": key, "asset_dependencies": False})


def router(force: bool = False) -> Router:
    """The router over the current tool catalog, rebuilding the graph when its key changed."""
    now = time.monotonic()
    if _state["router"] is not None and not force and now - _state["checked"] < RECHECK_SECONDS:
        return _state["router"]

    schemas = str(unreal.ToolsetRegistry.get_all_toolset_json_schemas())
    key = cache_key(schemas)
    _state["checked"] = now
    if _state["router"] is not None and key == _state["key"] and not force:
        return _state["router"]

    close()
    path = _database_path()
    graph = None if force else _open_cache(path, key)
    if graph is None:
        _build(path, schemas, key)
        graph = Graph(path, readonly=True)
    try:
        built = str(graph.get_meta("generated_at") or "")
        current = Router(graph)
    except Exception:
        # Never keep the file open without a router to show for it: the next call would
        # try to rebuild it, and Windows cannot replace an open file.
        _close_quietly(graph)
        raise
    _state.update(graph=graph, router=current, key=key, checked=now, built=built)
    return current


def cached_graph() -> Graph | None:
    """The index if a tool already opened it, without building or checking it: for lookups
    that only want its class hierarchy when it is at hand."""
    return _state["graph"]


def summary() -> str:
    """What the index holds, for the refresh tool."""
    graph = _state["graph"]
    if graph is None:
        return "The index has not been built yet."
    counts = graph.stats()["nodes"]
    native = graph.get_meta("native_classes", 0) or 0
    return (
        f"Index built {_state['built']}: {counts.get('toolset', 0)} toolsets, {counts.get('tool', 0)} tools, "
        f"{counts.get('asset', 0)} assets, {counts.get('skill', 0)} skills, {native} native actor and component classes. "
        "It holds asset names and classes as of that time, not references: reference questions are answered from the "
        "live Asset Registry, route checks the assets it prints there too, and actors are found in the open level "
        "when a request names one."
    )
