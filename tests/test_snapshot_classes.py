"""Native classes and the open level's actors: exported, stored in the graph, and read back.

The export half runs against the stand-in engine modules in tests/stub_unreal.py (only
the names of the calls and classes are the engine's), the build half on the invented
snapshot in tests/fixtures.py. Old snapshots, without either part, must build as before.
"""

from __future__ import annotations

import importlib
import json
import os
import shutil
import tempfile
import unittest
from typing import Any
from unittest import mock

from tests import fixtures, stub_unreal
from ucli import snapshot as snapshots
from ucli.graph import Graph, query
from ucli.graph.build import BUILD_VERSION, build_from_snapshot

MAIN = stub_unreal.LEVEL
LAMP1 = "/Game/__ExternalActors__/Stages/Main/0/AB/LAMP1"
LAMP2 = "/Game/__ExternalActors__/Stages/Main/0/CD/LAMP2"


def native_classes() -> dict[str, dict[str, str]]:
    return {
        "Actor": {"parent": "Object", "path": "/Script/Engine.Actor"},
        "Light": {"parent": "Actor", "path": "/Script/Engine.Light"},
        "PointLight": {"parent": "Light", "path": "/Script/Engine.PointLight"},
        "ActorComponent": {"parent": "Object", "path": "/Script/Engine.ActorComponent"},
        "SceneComponent": {"parent": "ActorComponent", "path": "/Script/Engine.SceneComponent"},
        "Prop": {"parent": "Actor", "path": "/Script/Demo.Prop"},
    }


def level_actors() -> dict[str, Any]:
    return {
        "level": MAIN,
        "total": 2,
        "actors": [
            {"label": "Lamp_North", "class": "BP_Lamp_C", "path": f"{MAIN}.Main:PersistentLevel.Lamp_UAID_1", "package": LAMP1},
            # No package given: found by its object name among the level's actors.
            {"label": "Lamp_South", "class": "BP_TallLamp_C", "path": f"{MAIN}.Main:PersistentLevel.Lamp_UAID_2", "package": ""},
        ],
    }


def build(**parts: Any) -> Graph:
    graph = Graph()
    data = fixtures.snapshot()
    data.update(parts)
    build_from_snapshot(graph, data, fixtures.lexicon())
    return graph


class EditorCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ucli_snapshot_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.unreal = stub_unreal.install(self.dir)
        self.addCleanup(stub_unreal.uninstall)
        self.export = importlib.import_module("unrealcli_editor.export")
        self.state = importlib.import_module("unrealcli_editor.state")
        self.addCleanup(self.state.close)


# -- the export ------------------------------------------------------------------------------


class NativeClassExportTests(EditorCase):
    def test_actor_and_component_classes_with_their_parents_and_script_paths(self):
        found = self.export.collect_native_classes()
        self.assertEqual(found["Actor"], {"parent": "Object", "path": "/Script/Engine.Actor"})
        self.assertEqual(found["PointLight"], {"parent": "Light", "path": "/Script/Engine.PointLight"})
        self.assertEqual(found["Prop"], {"parent": "Actor", "path": "/Script/Demo.Prop"})
        self.assertEqual(found["ActorComponent"], {"parent": "Object", "path": "/Script/Engine.ActorComponent"})
        self.assertEqual(found["StaticMeshComponent"]["parent"], "MeshComponent")
        for other in ("Paint", "Object", "EditorActorSubsystem", "World"):
            self.assertNotIn(other, found)  # not an actor or a component
        self.assertTrue(any("native actor and component classes" in str(entry) for entry in self.unreal.logged))

    def test_classes_a_blueprint_generated_are_left_out_and_renamed_wrappers_use_the_native_name(self):
        generated = type("BP_Door_C", (stub_unreal.Actor,), {"static_class": classmethod(lambda cls: stub_unreal.StubClass("BP_Door_C", "/Game/Doors/BP_Door.BP_Door_C"))})
        renamed = type("ScriptOnlyName", (stub_unreal.Actor,), {"static_class": classmethod(lambda cls: stub_unreal.StubClass("NativeName", "/Script/Engine.NativeName"))})
        self.unreal.BP_Door_C = generated
        self.unreal.ScriptOnlyName = renamed
        found = self.export.collect_native_classes()
        self.assertNotIn("BP_Door_C", found)
        self.assertEqual(found["NativeName"], {"parent": "Actor", "path": "/Script/Engine.NativeName"})
        self.assertNotIn("ScriptOnlyName", found)

    def test_the_count_is_capped_in_name_order_and_logged(self):
        found = self.export.collect_native_classes(limit=3)
        self.assertEqual(len(found), 3)
        self.assertEqual(list(found), sorted(found))
        logged = [str(entry) for entry in self.unreal.logged if "native actor and component classes" in str(entry)]
        self.assertTrue(logged and "(kept 3, the cap)" in logged[-1], logged)

    def test_an_engine_without_the_root_classes_exports_none(self):
        del self.unreal.Actor, self.unreal.ActorComponent
        self.assertEqual(self.export.collect_native_classes(), {})


class LevelActorExportTests(EditorCase):
    def test_the_open_level_and_its_actors(self):
        found = self.export.collect_level_actors()
        self.assertEqual(found["level"], MAIN)
        self.assertEqual(found["total"], 2)
        self.assertEqual(
            found["actors"][0],
            {"label": "Lamp_North", "class": "BP_Lamp_C", "path": f"{MAIN}.Main:PersistentLevel.Lamp_UAID_1", "package": LAMP1},
        )

    def test_no_open_level_or_no_actors_gives_nothing(self):
        self.unreal.flaky_actors = True
        self.assertEqual(self.export.collect_level_actors(), {})
        self.unreal.world = None
        self.assertEqual(self.export.collect_level_actors(), {})

    def test_the_snapshot_holds_both_and_the_log_counts_them(self):
        self.unreal.SystemLibrary.get_project_name = lambda: "Demo"
        path = self.export.write_snapshot(os.path.join(self.dir, "out", "snapshot.json"))
        with open(path, encoding="utf-8") as handle:
            data = json.load(handle)
        self.assertEqual(data["snapshot_version"], 2)
        self.assertIn("PointLight", data["native_classes"])
        self.assertEqual([row["label"] for row in data["level_actors"]["actors"]], ["Lamp_North", "Lamp_South"])
        self.assertTrue(any("2 actors of the open level" in str(entry) for entry in self.unreal.logged))
        # The catalog alone: classes still come, the level does not (it has no asset node to hang on).
        catalog_only = self.export.collect_snapshot(include_assets=False)
        self.assertTrue(catalog_only["native_classes"])
        self.assertEqual(catalog_only["level_actors"], {})


# -- the build -----------------------------------------------------------------------------


class NativeClassBuildTests(unittest.TestCase):
    def test_native_classes_become_class_nodes_with_is_a_edges(self):
        graph = build(native_classes=native_classes())
        self.addCleanup(graph.close)
        light = graph.node("class", "PointLight")
        self.assertEqual(light.data, {"path": "/Script/Engine.PointLight", "module": "Engine", "native": True})
        self.assertEqual([name for name, _depth in query.class_ancestors(graph, "PointLight")], ["PointLight", "Light", "Actor", "Object"])
        self.assertIn("SceneComponent", query.class_descendants(graph, "ActorComponent"))
        self.assertEqual(graph.get_meta("native_classes"), 6)

    def test_a_class_the_catalog_already_named_gets_the_native_mark(self):
        plain = build()
        self.addCleanup(plain.close)
        self.assertNotIn("native", plain.node("class", "Prop").data)
        graph = build(native_classes=native_classes())
        self.addCleanup(graph.close)
        self.assertEqual(graph.node("class", "Prop").data["native"], True)
        self.assertEqual(graph.node("class", "Prop").data["path"], "/Script/Demo.Prop")

    def test_entries_of_the_wrong_shape_are_skipped(self):
        graph = build(native_classes={"Junk": "text", "BP_Door": {"path": "/Game/Doors/BP_Door.BP_Door_C"}, "Mismatch": {"path": "/Script/Engine.Other"}, "": {"path": "/Script/Engine."}})
        self.addCleanup(graph.close)
        for name in ("Junk", "BP_Door", "Mismatch", "Other"):
            self.assertIsNone(graph.node("class", name), name)
        self.assertEqual(graph.get_meta("native_classes"), 0)


class LevelActorBuildTests(unittest.TestCase):
    def test_the_actors_the_listing_holds_take_their_labels(self):
        graph = build(level_actors=level_actors())
        self.addCleanup(graph.close)
        north = graph.find_by_name("actor", "lamp north")  # a name lookup ignores case and separators
        self.assertEqual([node.key for node in north], [LAMP1])
        self.assertEqual(north[0].name, "Lamp_North")
        self.assertEqual(north[0].data["path"], f"{MAIN}.Main:PersistentLevel.Lamp_UAID_1")
        self.assertEqual(north[0].data["class"], "BP_Lamp_C")
        self.assertEqual(north[0].data["label"], "Lamp_North")
        south = graph.find_by_name("actor", "Lamp_South")
        self.assertEqual([node.key for node in south], [LAMP2])
        # Edges and what the registry said stay as they were.
        self.assertEqual(south[0].data["class"], "BP_TallLamp_C")
        self.assertIn("modules", south[0].data)
        self.assertEqual(graph.count("actor"), 2)
        main = graph.node("asset", MAIN)
        self.assertEqual(sum(query.level_contents(graph, main).values()), 2)
        tall = graph.node("asset", "/Game/Props/BP_TallLamp")
        self.assertIn(LAMP2, [node.key for node, _hops in query.referencers(graph, tall, 1)])
        self.assertEqual(graph.get_meta("level_actors"), {"level": MAIN, "labeled": 2, "added": 0})

    def test_actors_of_a_level_saved_in_one_file_get_nodes_of_their_own(self):
        data = level_actors()
        flat = "/Game/Stages/Flat"
        data["actors"].append({"label": "Crate_01", "class": "StaticMeshActor", "path": f"{flat}.Flat:PersistentLevel.StaticMeshActor_3", "package": flat})
        graph = Graph()
        self.addCleanup(graph.close)
        snapshot = fixtures.snapshot()
        snapshot["assets"].append({"package": flat, "name": "Flat", "class": "World", "deps": [], "tags": {}})
        snapshot["level_actors"] = data
        build_from_snapshot(graph, snapshot, fixtures.lexicon())
        crate = graph.find_by_name("actor", "Crate_01")
        self.assertEqual([node.key for node in crate], [f"{flat}.Flat:PersistentLevel.StaticMeshActor_3"])
        self.assertEqual(crate[0].data, {"label": "Crate_01", "path": f"{flat}.Flat:PersistentLevel.StaticMeshActor_3", "class": "StaticMeshActor"})
        self.assertEqual(dict(query.level_contents(graph, graph.node("asset", flat))), {"StaticMeshActor": 1})
        self.assertEqual(graph.get_meta("level_actors")["added"], 1)

    def test_actors_of_a_level_the_graph_does_not_hold_or_without_a_label_are_skipped(self):
        data = {
            "level": "/Temp/Untitled_1",
            "actors": [
                {"label": "Cube", "class": "StaticMeshActor", "path": "/Temp/Untitled_1.Untitled_1:PersistentLevel.StaticMeshActor_0", "package": ""},
                {"label": "", "class": "StaticMeshActor", "path": f"{MAIN}.Main:PersistentLevel.Lamp_UAID_1", "package": LAMP1},
                {"label": "NoPath", "class": "StaticMeshActor", "path": "", "package": ""},
                "not a row",
            ],
        }
        graph = build(level_actors=data)
        self.addCleanup(graph.close)
        self.assertEqual(graph.count("actor"), 2)
        self.assertEqual(graph.find_by_name("actor", "Cube"), [])
        self.assertNotIn("label", graph.node("actor", LAMP1).data)

    def test_a_version_1_snapshot_builds_as_before(self):
        old = build()
        self.addCleanup(old.close)
        new = build(native_classes={}, level_actors={})
        self.addCleanup(new.close)
        self.assertEqual(old.stats()["nodes"], new.stats()["nodes"])
        self.assertEqual(old.stats()["edges"], new.stats()["edges"])
        self.assertIsNone(old.get_meta("level_actors"))

    def test_load_gives_an_old_snapshot_the_parts_it_lacks(self):
        directory = tempfile.mkdtemp(prefix="ucli_snapshot_")
        self.addCleanup(shutil.rmtree, directory, ignore_errors=True)
        path = os.path.join(directory, "old.json")
        old = {key: value for key, value in fixtures.snapshot().items() if key not in ("class_parents", "skills")}
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(old, handle)
        data = snapshots.load(path)
        self.assertEqual((data["native_classes"], data["level_actors"], data["class_parents"], data["skills"]), ({}, {}, {}, {}))
        self.assertEqual(data["assets"], old["assets"])
        with open(path, "w", encoding="utf-8") as handle:
            json.dump(old["toolsets"], handle)  # a bare registry dump
        self.assertEqual(snapshots.load(path)["level_actors"], {})


# -- the index inside the editor -----------------------------------------------------------


class EditorIndexTests(EditorCase):
    def test_the_editor_index_holds_the_native_classes_and_says_so(self):
        graph = self.state.router().graph
        self.assertTrue(graph.node("class", "PointLight").data["native"])
        self.assertEqual([name for name, _d in query.class_ancestors(graph, "PointLightComponent")][:3], ["PointLightComponent", "LightComponent", "LightComponentBase"])
        self.assertEqual(graph.count("actor"), 2)  # only what the asset listing holds: no labels cached
        self.assertNotIn("label", graph.node("actor", LAMP1).data)
        self.assertRegex(self.state.summary(), r"\d+ native actor and component classes")

    def test_new_build_code_rebuilds_the_cache(self):
        from ucli.graph import build as graph_build

        builds = mock.patch.object(self.state, "build_database", wraps=self.state.build_database)
        counted = builds.start()
        self.addCleanup(builds.stop)
        self.state.router()
        self.assertEqual(self.state.cache_key("[]")["build"], BUILD_VERSION)
        self.state.close()
        self.state.router()  # the same plugin: the file is reused
        self.assertEqual(counted.call_count, 1)
        with mock.patch.object(graph_build, "BUILD_VERSION", BUILD_VERSION + 1):
            self.state.close()
            self.state.router()
        self.assertEqual(counted.call_count, 2)

    def test_the_cached_graph_is_only_what_is_already_open(self):
        self.assertIsNone(self.state.cached_graph())
        graph = self.state.router().graph
        self.assertIs(self.state.cached_graph(), graph)


if __name__ == "__main__":
    unittest.main()
