"""Collects a snapshot of the editor's tools, the project's assets and the open level.

Runs inside the Unreal editor (it imports ``unreal``). The snapshot is plain JSON and is
what ``ucli.graph.build.build_from_snapshot`` turns into the knowledge graph.

Nothing here modifies the project or loads an asset: it reads the Toolset Registry, the
Asset Registry, the Python wrapper types of the native classes and the actors of the
level that is already open.
"""

from __future__ import annotations

import datetime
import json
import os
import warnings
from typing import Any, Iterable

import unreal

from ucli.text import short_class_name

# 2: native Actor and ActorComponent classes ("native_classes") and the open level's
# actors ("level_actors"). A version 1 snapshot has neither and still builds.
SNAPSHOT_VERSION = 2
_TAGS = ("ParentClass", "NativeParentClass", "BlueprintType", "PrimaryAssetType")
_PYTHON_BASES = frozenset({"_ObjectBase", "_WrapperBase", "object"})
# The native classes a request can place or attach: actors and components. Every class
# below them is exported with its parent and script path, up to a cap.
NATIVE_ROOTS = ("Actor", "ActorComponent")
MAX_NATIVE_CLASSES = 10000
MAX_LEVEL_ACTORS = 20000


def collect_toolsets() -> list[dict[str, Any]]:
    """Every registered toolset with its tools and schemas, as the registry reports them."""
    if not unreal.ToolsetRegistry.is_available():
        return []
    return json.loads(str(unreal.ToolsetRegistry.get_all_toolset_json_schemas()) or "[]")


def content_roots() -> list[str]:
    """The project's own content roots: ``/Game`` plus content plugins that live in the project."""
    roots = ["/Game"]
    try:
        for path in unreal.ToolsetLibrary.get_plugin_content_paths(False):
            root = "/" + str(path).strip("/")
            if root not in roots:
                roots.append(root)
    except Exception:  # noqa: BLE001 - the helper is engine-version dependent
        pass
    return roots


def collect_assets(roots: Iterable[str] | None = None, with_dependencies: bool = True) -> list[dict[str, Any]]:
    """Assets under the given roots with class, registry tags and package dependencies.

    ``with_dependencies=False`` skips the per-asset dependency query, which is what takes
    time on a large project. The in-editor router uses that: it only needs names and
    classes, and asks the live registry when a question is about references.
    """
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    registry.wait_for_completion()
    options = unreal.AssetRegistryDependencyOptions(
        include_soft_package_references=True,
        include_hard_package_references=True,
        include_searchable_names=False,
        include_soft_management_references=False,
        include_hard_management_references=False,
    )
    rows: list[dict[str, Any]] = []
    seen: set[str] = set()
    for root in roots or content_roots():
        for asset in registry.get_assets_by_path(root, recursive=True) or []:
            package = str(asset.package_name)
            key = f"{package}.{asset.asset_name}"
            if key in seen:
                continue
            seen.add(key)
            tags: dict[str, str] = {}
            for tag in _TAGS:
                try:
                    value = asset.get_tag_value(tag)
                except Exception:  # noqa: BLE001
                    value = None
                if value not in (None, "", "None"):
                    tags[tag] = str(value)
            rows.append(
                {
                    "package": package,
                    "name": str(asset.asset_name),
                    "class": str(asset.asset_class_path.asset_name),
                    "deps": sorted(str(dep) for dep in (registry.get_dependencies(asset.package_name, options) or [])) if with_dependencies else [],
                    "tags": tags,
                }
            )
    return rows


def _titles(node: Any, found: set[str]) -> None:
    if isinstance(node, dict):
        title = node.get("title")
        if isinstance(title, str) and "/Script/" in title:
            found.add(short_class_name(title))
        for value in node.values():
            _titles(value, found)
    elif isinstance(node, list):
        for value in node:
            _titles(value, found)


def collect_class_parents(toolsets: list[dict[str, Any]], assets: list[dict[str, Any]]) -> dict[str, list[str]]:
    """``{class: [parent, grandparent, ...]}`` for every class the tools or assets mention.

    The chain comes from the Python wrapper types' MRO, which mirrors the native class
    hierarchy. Classes without a Python wrapper are skipped.
    """
    names: set[str] = set()
    for toolset in toolsets:
        for tool in toolset.get("tools") or []:
            _titles(tool.get("inputSchema"), names)
            _titles(tool.get("outputSchema"), names)
    for row in assets:
        if row.get("class"):
            names.add(str(row["class"]))
        for tag in ("ParentClass", "NativeParentClass"):
            value = str((row.get("tags") or {}).get(tag) or "")
            if "/Script/" in value:
                names.add(short_class_name(value.split("'")[1] if "'" in value else value))
    parents: dict[str, list[str]] = {}
    for name in sorted(names):
        wrapper = getattr(unreal, name, None)
        if isinstance(wrapper, type):
            chain = [base.__name__ for base in wrapper.__mro__[1:] if base.__name__ not in _PYTHON_BASES]
            if chain:
                parents[name] = chain
    return parents


# -- native classes ----------------------------------------------------------------------


def _native(wrapper: type) -> tuple[str, str]:
    """``(class name, script path)`` of a wrapper type's native class, or ``("", "")``.

    The name is the native one: a Python wrapper can be renamed for scripting.
    """
    try:
        native = wrapper.static_class()
        return str(native.get_name()), str(native.get_path_name())
    except Exception:  # noqa: BLE001 - a type without a native class
        return "", ""


def _parent_of(wrapper: type) -> str:
    """The native parent class of a wrapper type: the next base in its MRO that has one."""
    for base in wrapper.__mro__[1:]:
        if base.__name__ in _PYTHON_BASES:
            continue
        name, _path = _native(base)
        if name:
            return name
    return ""


def collect_native_classes(limit: int = MAX_NATIVE_CLASSES) -> dict[str, dict[str, str]]:
    """``{class: {"parent": parent class, "path": "/Script/<Module>.<Name>"}}`` for native
    classes that derive from Actor or ActorComponent, the two included.

    Read from the wrapper types the ``unreal`` module holds for native classes: nothing is
    loaded. Classes outside ``/Script/`` (generated by Blueprints) are left out, and at most
    ``limit`` are kept, in name order so that the same classes are kept on every run. The
    editor log says how many were found.
    """
    roots = tuple(wrapper for wrapper in (getattr(unreal, name, None) for name in NATIVE_ROOTS) if isinstance(wrapper, type))
    if not roots:
        return {}
    found: dict[str, dict[str, str]] = {}
    total = 0
    with warnings.catch_warnings():
        warnings.simplefilter("ignore")  # deprecated aliases warn when looked up
        names = sorted(set(dir(unreal)) | set(vars(unreal)))
        for attribute in names:
            try:
                wrapper = getattr(unreal, attribute, None)
                if not isinstance(wrapper, type) or not issubclass(wrapper, roots):
                    continue
            except Exception:  # noqa: BLE001 - one bad attribute must not stop the export
                continue
            name, path = _native(wrapper)
            if not name or not path.startswith("/Script/") or name in found:
                continue
            total += 1
            if len(found) < limit:
                found[name] = {"parent": _parent_of(wrapper), "path": path}
    kept = f" (kept {len(found)}, the cap)" if total > len(found) else ""
    unreal.log(f"UnrealCLI: {total} native actor and component classes{kept}")
    return found


# -- the open level ------------------------------------------------------------------------


def editor_world() -> Any:
    """The world open in the editor, or None when there is none."""
    try:
        return unreal.get_editor_subsystem(unreal.UnrealEditorSubsystem).get_editor_world()
    except Exception:  # noqa: BLE001 - no editor world (a commandlet, or the editor is shutting down)
        return None


def level_package(world: Any) -> str:
    """``/Game/Maps/Arena`` for the world ``/Game/Maps/Arena.Arena``; "" when unknown."""
    try:
        path = str(world.get_path_name()) if world is not None else ""
    except Exception:  # noqa: BLE001
        return ""
    return path.split(".", 1)[0] if path.startswith("/") else ""


def level_actors() -> list[Any]:
    """Every actor of the editor's world, in one call."""
    return list(unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors() or [])


def actor_package(actor: Any) -> str:
    """The package an actor is saved in: its own file in a level saved one file per actor,
    else its level's. "" when the engine cannot say."""
    try:
        return str(actor.get_package().get_name())
    except Exception:  # noqa: BLE001 - an engine without the call
        return ""


def class_name(item: Any) -> str:
    try:
        return str(item.get_class().get_name())
    except Exception:  # noqa: BLE001
        return ""


def collect_level_actors(limit: int = MAX_LEVEL_ACTORS) -> dict[str, Any]:
    """The open level and its actors: ``{"level", "total", "actors": [{"label", "class",
    "path", "package"}]}``, at most ``limit`` actors; ``{}`` when no level is open.

    ``path`` is the object path the engine's tools take in a refPath
    (``/Game/Maps/Arena.Arena:PersistentLevel.StaticMeshActor_3``) and ``package`` the file
    the actor is saved in, when the engine says.
    """
    level = level_package(editor_world())
    if not level:
        return {}
    try:
        actors = level_actors()
    except Exception:  # noqa: BLE001 - no actors to list
        return {}
    rows: list[dict[str, str]] = []
    for actor in actors[:limit]:
        try:
            rows.append({"label": str(actor.get_actor_label()), "class": class_name(actor), "path": str(actor.get_path_name()), "package": actor_package(actor)})
        except Exception:  # noqa: BLE001 - an actor being destroyed
            continue
    return {"level": level, "total": len(actors), "actors": rows}


def collect_skills() -> dict[str, str]:
    """Agent skills (path -> description) through the registry's own tool, when it answers at once."""
    try:
        result = unreal.ToolsetRegistry.execute_tool("ToolsetRegistry.AgentSkillToolset", "ListSkills", "{}")
        if result is None or not result.is_complete or result.error:
            return {}
        payload = json.loads(str(result.value))
        skills = payload.get("returnValue") if isinstance(payload, dict) else None
        return {str(path): str(description) for path, description in (skills or {}).items()}
    except Exception:  # noqa: BLE001 - optional data; never fail the export for it
        return {}


def collect_snapshot(include_assets: bool = True, include_skills: bool = True) -> dict[str, Any]:
    toolsets = collect_toolsets()
    assets = collect_assets() if include_assets else []
    return {
        "snapshot_version": SNAPSHOT_VERSION,
        "source": "editor",
        "engine_version": str(unreal.SystemLibrary.get_engine_version()),
        "project": str(unreal.SystemLibrary.get_project_name() if hasattr(unreal.SystemLibrary, "get_project_name") else unreal.Paths.get_base_filename(unreal.Paths.get_project_file_path())),
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "toolsets": toolsets,
        "assets": assets,
        "class_parents": collect_class_parents(toolsets, assets),
        "native_classes": collect_native_classes(),
        # Without the asset listing the level is not in the graph, so its actors have no home.
        "level_actors": collect_level_actors() if include_assets else {},
        "skills": collect_skills() if include_skills else {},
    }


def default_output_directory() -> str:
    return os.path.join(str(unreal.Paths.convert_relative_path_to_full(unreal.Paths.project_saved_dir())), "UnrealCLI")


def write_snapshot(path: str | None = None, include_assets: bool = True) -> str:
    """Write the snapshot JSON and return its path."""
    path = path or os.path.join(default_output_directory(), "snapshot.json")
    os.makedirs(os.path.dirname(path), exist_ok=True)
    snapshot = collect_snapshot(include_assets=include_assets)
    temporary = path + ".tmp"
    with open(temporary, "w", encoding="utf-8") as handle:
        json.dump(snapshot, handle)
    os.replace(temporary, path)
    level = snapshot["level_actors"]
    unreal.log(
        f"UnrealCLI snapshot: {len(snapshot['toolsets'])} toolsets, {len(snapshot['assets'])} assets, "
        f"{len(snapshot['class_parents'])} classes, {len(snapshot['native_classes'])} native actor and component classes, "
        f"{len(level.get('actors') or [])} actors of the open level, {len(snapshot['skills'])} skills -> {path}"
    )
    return path
