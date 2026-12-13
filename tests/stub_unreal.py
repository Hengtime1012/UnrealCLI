"""Stand-in ``unreal`` and ``toolset_registry`` modules for testing the editor plugin.

The plugin's editor code imports modules that exist only inside the Unreal editor. These
stand-ins hold just enough of the Toolset Registry, the Asset Registry, the editor's world
and the toolset decorators for ``unrealcli`` and ``unrealcli_editor`` to import and run
over the invented catalog and project in tests/fixtures.py. Only the names of the calls
and classes are the engine's; what they return is made up here, so a passing test says
the plugin's own logic holds, not that the engine behaves this way.

The world is the invented level ``/Game/Stages/Main`` with its two placed lamps (the
level's external actor packages in the fixture rows). Tests add actors to
``unreal.level_actors`` or replace ``unreal.world``.
"""

from __future__ import annotations

import copy
import json
import os
import sys
import types
from typing import Any

from tests import fixtures

ENGINE_MODULES = ("unreal", "toolset_registry", "toolset_registry.registration")
_replaced: dict[str, Any] = {}

LEVEL = "/Game/Stages/Main"
LEVEL_OBJECT = f"{LEVEL}.Main"


class AssetRegistry:
    """The registry calls the plugin makes, over rows shaped like ``fixtures.assets()``."""

    def __init__(self, rows: list[dict[str, Any]]) -> None:
        self.rows = rows

    def wait_for_completion(self) -> None:
        pass

    @staticmethod
    def _asset(row: dict[str, Any]) -> types.SimpleNamespace:
        return types.SimpleNamespace(
            package_name=row["package"],
            asset_name=row["name"],
            asset_class_path=types.SimpleNamespace(asset_name=row["class"]),
            get_tag_value=lambda tag: row["tags"].get(tag),
        )

    def get_assets_by_path(self, root: str, recursive: bool = False) -> list[types.SimpleNamespace]:
        root = root.rstrip("/")
        return [self._asset(row) for row in self.rows if row["package"].startswith(root + "/") and (recursive or row["package"].rsplit("/", 1)[0] == root)]

    def get_assets_by_package_name(self, package: str) -> list[types.SimpleNamespace]:
        package = str(package)
        if not package.startswith("/Game/"):
            # Engine and plugin content is in the real registry too; the fixture rows are only the project.
            return [types.SimpleNamespace(package_name=package, asset_name=package.rsplit("/", 1)[-1])]
        return [self._asset(row) for row in self.rows if row["package"] == package]

    def get_assets(self, ar_filter: types.SimpleNamespace) -> list[types.SimpleNamespace]:
        return [asset for root in ar_filter.package_paths for asset in self.get_assets_by_path(root, ar_filter.recursive_paths)]

    def get_dependencies(self, package: str, _options: Any) -> list[str]:
        return [dep for row in self.rows if row["package"] == str(package) for dep in row["deps"]]

    def get_referencers(self, package: str, _options: Any) -> list[str]:
        return [row["package"] for row in self.rows if str(package) in row["deps"]]


# -- objects, actors and components --------------------------------------------------------


class StubClass:
    """What ``get_class()`` and ``static_class()`` return: a name and a path."""

    def __init__(self, name: str, path: str) -> None:
        self._name = name
        self._path = path

    def get_name(self) -> str:
        return self._name

    def get_path_name(self) -> str:
        return self._path


class _ObjectBase:
    """The behavior every stand-in object shares: a name, a path, a class and properties.

    Named like the engine's own wrapper base, so the exporter's walk up a class's MRO
    skips it as it skips the real one.
    """

    _module = "Engine"

    def __init__(self, name: str = "", path: str = "", class_name: str = "", class_path: str = "", package: str = "", **properties: Any) -> None:
        self._name = name
        self._path = path
        self._class_name = class_name
        self._class_path = class_path
        self._package = package
        self._properties = dict(properties)

    @classmethod
    def static_class(cls) -> StubClass:
        return StubClass(cls.__name__, f"/Script/{cls._module}.{cls.__name__}")

    def get_class(self) -> StubClass:
        if self._class_name:
            return StubClass(self._class_name, self._class_path or f"/Script/{self._module}.{self._class_name}")
        return type(self).static_class()

    def get_name(self) -> str:
        return self._name

    def get_path_name(self) -> str:
        return self._path

    def get_package(self) -> "_ObjectBase":
        return _ObjectBase(name=self._package or self._path.split(".", 1)[0])

    def get_editor_property(self, name: str) -> Any:
        if name not in self._properties:
            raise Exception(f"Failed to find property '{name}' on '{self._name}'")  # the engine raises a plain Exception too
        return self._properties[name]


class Object(_ObjectBase):
    pass


class Actor(Object):
    def __init__(self, label: str = "", components: Any = (), **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._label = label
        self._components = list(components)
        self._properties.setdefault("root_component", self._components[0] if self._components else None)

    def get_actor_label(self) -> str:
        return self._label

    def get_components_by_class(self, component_class: type) -> list[Any]:
        return [component for component in self._components if isinstance(component, component_class)]


class ActorComponent(Object):
    pass


class SceneComponent(ActorComponent):
    pass


class PrimitiveComponent(SceneComponent):
    def __init__(self, materials: Any = (), **kwargs: Any) -> None:
        super().__init__(**kwargs)
        self._materials = list(materials)

    def get_num_materials(self) -> int:
        return len(self._materials)

    def get_material(self, index: int) -> Any:
        return self._materials[index]


class MeshComponent(PrimitiveComponent):
    def get_materials(self) -> list[Any]:
        return list(self._materials)


class StaticMeshComponent(MeshComponent):
    pass


class SkinnedMeshComponent(MeshComponent):
    pass


class SkeletalMeshComponent(SkinnedMeshComponent):
    pass


class ShapeComponent(PrimitiveComponent):
    pass


class SphereComponent(ShapeComponent):
    pass


class LightComponentBase(SceneComponent):
    pass


class LightComponent(LightComponentBase):
    pass


class PointLightComponent(LightComponent):
    pass


class StaticMeshActor(Actor):
    pass


class Light(Actor):
    pass


class PointLight(Light):
    pass


class EditorActorSubsystem:
    """A type to look a subsystem up by, as the engine's ``get_editor_subsystem`` takes one."""


class UnrealEditorSubsystem:
    pass


ENGINE_CLASSES = (
    Object, Actor, ActorComponent, SceneComponent, PrimitiveComponent, MeshComponent, StaticMeshComponent,
    SkinnedMeshComponent, SkeletalMeshComponent, ShapeComponent, SphereComponent, LightComponentBase,
    LightComponent, PointLightComponent, StaticMeshActor, Light, PointLight,
)


def asset(package: str, name: str = "") -> Object:
    """A loaded asset as a component would hold it: an object at ``<package>.<name>``."""
    name = name or package.rsplit("/", 1)[-1]
    return Object(name=name, path=f"{package}.{name}")


def actor(label: str, name: str, cls: type = StaticMeshActor, level: str = LEVEL, package: str = "", components: Any = (), **kwargs: Any) -> Actor:
    """A placed actor of ``level`` whose object path is the one the level toolset prints."""
    level_object = f"{level}.{level.rsplit('/', 1)[-1]}"
    path = f"{level_object}:PersistentLevel.{name}"
    made = cls(label=label, name=name, path=path, package=package or level, components=components, **kwargs)
    for component in made._components:
        if not component._path:
            component._path = f"{path}.{component._name}"
    return made


def component(cls: type, name: str, **kwargs: Any) -> Any:
    """A component; its path is filled in when it is given to ``actor``."""
    return cls(name=name, **kwargs)


def default_level() -> list[Actor]:
    """The two lamps the fixture level places, each saved in its own external package."""
    cube = asset("/Engine/Basic/Cube")
    return [
        actor(
            "Lamp_North", "Lamp_UAID_1", fixture_class("Prop"), package="/Game/__ExternalActors__/Stages/Main/0/AB/LAMP1",
            class_name="BP_Lamp_C", class_path="/Game/Props/BP_Lamp.BP_Lamp_C",
            components=[
                component(SceneComponent, "DefaultSceneRoot"),
                component(StaticMeshComponent, "Shade", static_mesh=cube, materials=[asset("/Game/Paints/PT_Red")]),
            ],
        ),
        actor(
            "Lamp_South", "Lamp_UAID_2", fixture_class("Prop"), package="/Game/__ExternalActors__/Stages/Main/0/CD/LAMP2",
            class_name="BP_TallLamp_C", class_path="/Game/Props/BP_TallLamp.BP_TallLamp_C",
            components=[
                component(SceneComponent, "DefaultSceneRoot"),
                component(StaticMeshComponent, "Shade", static_mesh=cube, materials=[asset("/Game/Paints/PT_Blue")]),
            ],
        ),
    ]


_FIXTURE_TYPES: dict[str, type] = {}


def fixture_class(name: str) -> type:
    """The wrapper type of an invented class in tests/fixtures.py (``Prop`` is an Actor)."""
    if name not in _FIXTURE_TYPES:
        parents = fixtures.CLASS_PARENTS[name]
        engine = {cls.__name__: cls for cls in ENGINE_CLASSES}
        engine["Object"] = Object
        base: type = object
        for class_name in reversed([name, *parents]):
            if class_name in engine:
                base = engine[class_name]
            elif class_name in _FIXTURE_TYPES:
                base = _FIXTURE_TYPES[class_name]
            else:
                _FIXTURE_TYPES[class_name] = type(class_name, (base,), {"_module": "Demo"})
                base = _FIXTURE_TYPES[class_name]
    return _FIXTURE_TYPES[name]


def _execute_tool(toolset: str, tool: str, _arguments: str) -> types.SimpleNamespace:
    if (toolset, tool) == ("ToolsetRegistry.AgentSkillToolset", "ListSkills"):
        return types.SimpleNamespace(is_complete=True, error="", value=json.dumps({"returnValue": fixtures.SKILLS}))
    return types.SimpleNamespace(is_complete=True, error=f"no tool {toolset}.{tool}", value="")


def _unreal(saved_dir: str) -> types.ModuleType:
    unreal = types.ModuleType("unreal")
    unreal.toolsets = fixtures.toolsets()  # what the Toolset Registry reports; tests may change it
    unreal.registry = AssetRegistry(copy.deepcopy(fixtures.assets()))
    unreal.logged = []
    unreal.uclass = lambda: (lambda cls: cls)
    unreal.ToolsetDefinition = type("ToolsetDefinition", (), {})
    unreal.ToolAccessMode = types.SimpleNamespace(READ="read", WRITE="write", EXECUTE="execute")
    unreal.ToolsetRegistry = types.SimpleNamespace(
        is_available=lambda: True,
        get_all_toolset_json_schemas=lambda: json.dumps(unreal.toolsets),
        execute_tool=_execute_tool,
    )
    unreal.AssetRegistryHelpers = types.SimpleNamespace(get_asset_registry=lambda: unreal.registry)
    unreal.AssetRegistryDependencyOptions = types.SimpleNamespace
    unreal.ARFilter = types.SimpleNamespace
    unreal.SystemLibrary = types.SimpleNamespace(get_engine_version=lambda: "0.0-test")
    unreal.Paths = types.SimpleNamespace(project_saved_dir=lambda: saved_dir, convert_relative_path_to_full=os.path.abspath)
    unreal.log = unreal.log_warning = unreal.logged.append
    # The engine classes the plugin checks objects against, then wrapper types for the
    # invented classes: the exporter reads the hierarchy from their MRO.
    for cls in ENGINE_CLASSES:
        setattr(unreal, cls.__name__, cls)
    for name in fixtures.CLASS_PARENTS:
        fixture_class(name)
    for name, cls in _FIXTURE_TYPES.items():
        if not hasattr(unreal, name):
            setattr(unreal, name, cls)
    # The editor's world: the level that is open and the actors placed in it.
    unreal.EditorActorSubsystem = EditorActorSubsystem
    unreal.UnrealEditorSubsystem = UnrealEditorSubsystem
    unreal.world = Object(name="Main", path=LEVEL_OBJECT, class_name="World")
    unreal.level_actors = default_level()
    unreal.actor_scans = []  # one entry per get_all_level_actors call
    unreal.flaky_actors = False  # when set, get_all_level_actors raises, as an editor without a world might

    def all_level_actors() -> list[Actor]:
        unreal.actor_scans.append(len(unreal.level_actors))
        if unreal.flaky_actors:
            raise RuntimeError("no editor world")
        return list(unreal.level_actors)

    subsystems = {
        EditorActorSubsystem: types.SimpleNamespace(get_all_level_actors=all_level_actors),
        UnrealEditorSubsystem: types.SimpleNamespace(get_editor_world=lambda: unreal.world),
    }
    unreal.get_editor_subsystem = lambda cls: subsystems[cls]
    return unreal


def _toolset_registry(unreal: types.ModuleType) -> tuple[types.ModuleType, types.ModuleType]:
    package = types.ModuleType("toolset_registry")
    package.__path__ = []  # a package, so its submodule can be imported by name
    package.modes = {}  # tool name -> the access mode it was declared with
    package.registered = []

    def tool_call(func: Any = None, mode: Any = None, meta: Any = None) -> Any:
        def declare(method: Any) -> Any:
            # As in the engine, a tool declared without a mode is EXECUTE.
            package.modes[getattr(method, "__func__", method).__name__] = unreal.ToolAccessMode.EXECUTE if mode is None else mode
            return method

        return declare if func is None else declare(func)

    class Registration:
        def __init__(self, toolset_classes: Any) -> None:
            self.toolset_classes = tuple(toolset_classes)

        def register(self) -> bool:
            package.registered.extend(self.toolset_classes)
            return True

        def unregister(self) -> None:
            package.registered[:] = [item for item in package.registered if item not in self.toolset_classes]

    registration = types.ModuleType("toolset_registry.registration")
    registration.Registration = Registration
    package.tool_call = tool_call
    package.registration = registration
    return package, registration


def _plugin_modules() -> list[str]:
    return [name for name in sys.modules if name in ("unrealcli", "unrealcli_editor") or name.startswith("unrealcli_editor.")]


def install(saved_dir: str) -> types.ModuleType:
    """Put the stand-ins in ``sys.modules`` and return the ``unreal`` one.

    Plugin modules imported earlier are set aside too, so the next import binds them to
    these stand-ins. ``uninstall`` puts everything back.
    """
    if _replaced:
        uninstall()
    for name in (*ENGINE_MODULES, *_plugin_modules()):
        _replaced[name] = sys.modules.pop(name, None)
    unreal = _unreal(saved_dir)
    package, registration = _toolset_registry(unreal)
    sys.modules.update({"unreal": unreal, "toolset_registry": package, "toolset_registry.registration": registration})
    return unreal


def uninstall() -> None:
    """Remove the stand-ins and the plugin modules imported against them."""
    for name in (*ENGINE_MODULES, *_plugin_modules()):
        sys.modules.pop(name, None)
    for name, module in _replaced.items():
        if module is not None:
            sys.modules[name] = module
    _replaced.clear()
