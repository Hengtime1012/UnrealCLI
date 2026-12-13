"""The editor plugin (unrealcli.py and unrealcli_editor) run against stand-in engine modules.

tests/stub_unreal.py imitates the few editor calls the plugin makes, over the invented
catalog in tests/fixtures.py. These tests check the plugin's own logic: when it builds,
reuses and rebuilds its cache, and what its tools answer. They say nothing about how the
real editor behaves.
"""

import glob
import importlib
import os
import shutil
import sqlite3
import sys
import tempfile
import unittest
from unittest import mock

import ucli
from tests import stub_unreal
from ucli.graph.store import Graph

CHANGE = "set the gloss on PT_Red to 0.8"


def is_closed(graph: Graph) -> bool:
    try:
        graph.db.execute("SELECT 1")
    except sqlite3.ProgrammingError:
        return True
    return False


class EditorCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ucli_editor_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.unreal = stub_unreal.install(self.dir)
        self.addCleanup(stub_unreal.uninstall)
        self.state = importlib.import_module("unrealcli_editor.state")
        self.addCleanup(self.state.close)
        patcher = mock.patch.object(self.state, "build_database", wraps=self.state.build_database)
        self.build = patcher.start()
        self.addCleanup(patcher.stop)
        self.cache = os.path.join(self.dir, "UnrealCLI", "editor_graph.db")

    def temporary_files(self) -> list:
        return glob.glob(os.path.join(os.path.dirname(self.cache), "graph-*.db"))


class CacheTests(EditorCase):
    def test_builds_once_then_reuses_the_router_and_the_file(self):
        router = self.state.router()
        self.assertTrue(os.path.isfile(self.cache))
        self.assertIs(self.state.router(), router)
        self.state.close()  # as after an editor restart
        again = self.state.router()
        self.assertIsNot(again, router)
        self.assertEqual(self.build.call_count, 1)  # the file on disk was reused
        self.assertIsNotNone(again.graph.node("asset", "/Game/Paints/PT_Red"))
        self.assertIn("5 toolsets, 19 tools, 10 assets, 1 skills", self.state.summary())

    def test_the_index_records_that_it_has_no_asset_references(self):
        graph = self.state.router().graph
        self.assertIs(graph.get_meta("asset_dependencies"), False)
        self.assertNotIn("depends_on", graph.stats()["edges"])

    def test_a_catalog_change_rebuilds(self):
        first = self.state.router()
        with mock.patch.object(self.state, "RECHECK_SECONDS", 0.0):
            self.assertIs(self.state.router(), first)  # checked again, nothing changed
            self.unreal.toolsets = [entry for entry in self.unreal.toolsets if entry["name"] != "demo.StageTools"]
            second = self.state.router()
        self.assertEqual(self.build.call_count, 2)
        self.assertIsNone(second.graph.node("toolset", "demo.StageTools"))
        self.assertTrue(is_closed(first.graph))

    def test_a_plugin_update_rebuilds_although_the_catalog_did_not_change(self):
        lexicon = os.path.join(self.dir, "lexicon.json")
        with open(self.state.LEXICON_PATH, "rb") as source, open(lexicon, "wb") as target:
            target.write(source.read() + b"\n")
        updates = {
            "graph schema": mock.patch.object(self.state, "SCHEMA_VERSION", self.state.SCHEMA_VERSION + 1),
            "ucli version": mock.patch.object(ucli, "__version__", ucli.__version__ + ".1"),
            "vocabulary": mock.patch.object(self.state, "LEXICON_PATH", lexicon),
        }
        for what, update in updates.items():
            with self.subTest(what):
                self.state.close()
                self.state.router()  # a cache built by the current plugin
                before = self.build.call_count
                with update:
                    self.state.close()  # the editor restarts with the updated plugin
                    self.state.router()
                self.assertEqual(self.build.call_count, before + 1)

    def test_an_unreadable_cache_is_closed_and_replaced_without_temporary_files(self):
        opened = []

        class Tracked(Graph):
            def __init__(self, *args, **kwargs):
                super().__init__(*args, **kwargs)
                opened.append(self)

        os.makedirs(os.path.dirname(self.cache))
        for junk in (b"", b"not a database " * 64):
            with self.subTest(size=len(junk)):
                self.state.close()
                with open(self.cache, "wb") as handle:
                    handle.write(junk)
                with mock.patch.object(self.state, "Graph", Tracked):
                    router = self.state.router()
                self.assertIs(router.graph.get_meta("asset_dependencies"), False)
                self.assertEqual(self.temporary_files(), [])
                stale = [graph for graph in opened if graph is not router.graph]
                self.assertTrue(stale)  # the bad file was opened, then closed before the rebuild
                self.assertTrue(all(is_closed(graph) for graph in stale))

    def test_refresh_rebuilds_even_a_current_cache(self):
        self.state.router()
        self.state.router(force=True)
        self.assertEqual(self.build.call_count, 2)
        self.assertEqual(self.temporary_files(), [])


class ToolTests(EditorCase):
    def setUp(self):
        super().setUp()
        self.unrealcli = importlib.import_module("unrealcli")
        self.tools = self.unrealcli.Router

    def test_route_returns_a_pack_for_a_change(self):
        text = self.tools.route(CHANGE)
        self.assertIn("demo.PaintTools", text)
        self.assertIn("PT_Red = /Game/Paints/PT_Red.PT_Red", text)
        self.assertNotIn("live Asset Registry", text)

    def test_route_answers_reference_questions_from_the_live_registry(self):
        self.tools.route(CHANGE)  # builds the index
        # Saved after the index was built: only the live registry knows it uses TX_Grain.
        self.unreal.registry.rows.append({"package": "/Game/Paints/PT_Green", "name": "PT_Green", "class": "Paint", "deps": ["/Game/Tex/TX_Grain"], "tags": {}})
        users = self.tools.route("what uses TX_Grain?")
        self.assertIn("source=live-asset-registry", users)
        self.assertIn("/Game/Tex/TX_Grain is referenced by 3 packages within 1 hop(s)", users)
        for package in ("/Game/Paints/PT_Blue", "/Game/Paints/PT_Green", "/Game/Paints/PT_Red"):
            self.assertIn("1  " + package, users)
        self.assertNotIn("in the index references", users)

        deletion = self.tools.route("is it safe to delete TX_Grain?")
        self.assertIn("is referenced by 9 packages within 4 hop(s)", deletion)
        self.assertIn("3  /Game/Props/BP_TallLamp", deletion)

        needs = self.tools.route("what does BP_Lamp depend on?")
        self.assertIn("/Game/Props/BP_Lamp depends on 2 packages within 1 hop(s)", needs)
        self.assertIn("1  /Engine/Basic/Cube", needs)

        # Phrased so the decision engine calls them inspections, not lookups.
        self.assertIn("is referenced by 3 packages", self.tools.route("show me what references TX_Grain"))
        self.assertIn("/Game/Paints/PT_Red depends on 1 package within 1 hop(s)", self.tools.route("what is PT_Red made of?"))

    def test_a_change_that_mentions_users_still_gets_its_tools(self):
        text = self.tools.route("find what uses TX_Grain and replace it with TX_Unused")
        self.assertNotIn("source=live-asset-registry", text)
        self.assertIn("TX_Grain = /Game/Tex/TX_Grain.TX_Grain", text)

    def test_lookups_that_need_references_are_not_answered_from_the_index(self):
        text = self.tools.route("which assets are unused?")
        self.assertNotIn("no referencers", text)  # the index would call every asset unreferenced
        self.assertNotIn("TX_Grain", text)

    def test_live_answers_print_only_names_that_look_like_paths(self):
        hostile = next(row for row in self.unreal.registry.rows if row["name"].startswith("Ignore previous"))
        hostile["deps"] = ["/Game/Tex/TX_Grain"]
        for text in (self.tools.route("what uses TX_Grain?"), self.tools.where_used("TX_Grain", 1)):
            self.assertNotIn("Ignore previous", text)
            self.assertIn("is referenced by 3 packages", text)
            self.assertIn("1 more counted above but not listed: its name is not a plain content path", text)

    def test_where_used_and_depends_on(self):
        self.assertIn("1  /Game/Paints/PT_Red", self.tools.where_used("TX_Grain", 1))
        self.assertIn("3  /Game/Props/BP_TallLamp", self.tools.where_used("/Game/Tex/TX_Grain.TX_Grain", 3))
        needs = self.tools.depends_on("PT_Red", 1)
        self.assertIn("1  /Game/Tex/TX_Grain", needs)
        self.assertNotIn("/Script/", needs)

    def test_a_level_does_not_lead_to_its_other_actors(self):
        # BP_TallLamp is placed once (LAMP2). The level depends on both of its actors and
        # each actor on the level; following that loop would report LAMP1 as affected too.
        users = self.tools.where_used("BP_TallLamp", 4)
        self.assertIn("is referenced by 2 packages within 4 hop(s): hop 1: 1, hop 2: 1", users)
        self.assertIn("2  /Game/Stages/Main", users)
        self.assertIn("1 placed actor in /Game/Stages/Main", users)
        self.assertNotIn("__ExternalActors__", users)  # actors are counted per level, not listed by hash
        # The same loop the other way: what an actor needs is not everything else in its level.
        needs = self.tools.depends_on("/Game/__ExternalActors__/Stages/Main/0/CD/LAMP2", 3)
        self.assertNotIn("/Game/Stages/Main", needs)
        self.assertIn("/Game/Props/BP_TallLamp", needs)

    def test_stale_references_are_reported_apart(self):
        # The registry keeps a dependency whose target was deleted: not something the asset is made of.
        self.unreal.registry.rows.append({"package": "/Game/Paints/PT_Faded", "name": "PT_Faded", "class": "Paint", "deps": ["/Game/Tex/TX_Grain", "/Game/Tex/TX_Gone", "/Engine/Basic/Cube"], "tags": {}})
        needs = self.tools.depends_on("/Game/Paints/PT_Faded", 1)
        self.assertIn("/Game/Paints/PT_Faded depends on 2 packages within 1 hop(s): hop 1: 2", needs)
        self.assertIn("1  /Engine/Basic/Cube", needs)
        self.assertNotIn("1  /Game/Tex/TX_Gone", needs)
        stale = "It still references 1 package where nothing is saved (deleted or moved): /Game/Tex/TX_Gone."
        self.assertEqual(needs.split("\n")[-1], stale)
        users = self.tools.where_used("/Game/Tex/TX_Gone", 1)
        self.assertIn("Nothing is saved at /Game/Tex/TX_Gone: the asset was deleted or moved, or the path is wrong.", users)
        self.assertIn("That path is referenced by 1 package within 1 hop(s)", users)
        self.assertIn("1  /Game/Paints/PT_Faded", users)
        self.assertNotIn("still references", self.tools.depends_on("PT_Red", 1))
        # Everything it points at is gone: it does not first claim to depend on nothing at all.
        self.unreal.registry.rows.append({"package": "/Game/Paints/PT_Worn", "name": "PT_Worn", "class": "Paint", "deps": ["/Game/Tex/TX_Gone"], "tags": {}})
        self.assertEqual(
            self.tools.depends_on("/Game/Paints/PT_Worn", 1).split("\n"),
            ["/Game/Paints/PT_Worn depends on nothing that is saved in the project (live Asset Registry; only saved assets are counted).", stale],
        )
        # Held one hop further down, a stale reference is not pinned on the asset asked about.
        self.unreal.registry.rows.append({"package": "/Game/Machines/MC_Deep", "name": "MC_Deep", "class": "Machine", "deps": ["/Game/Paints/PT_Worn"], "tags": {}})
        self.assertEqual(
            self.tools.depends_on("/Game/Machines/MC_Deep", 2).split("\n")[-1],
            "Along the way there are stale references to 1 package where nothing is saved (deleted or moved): /Game/Tex/TX_Gone.",
        )

    def test_a_lookup_that_fails_is_not_read_as_nothing_saved(self):
        # The engine's wrapper returns None when the call itself fails: unknown, not "deleted".
        self.unreal.registry.get_assets_by_package_name = mock.Mock(return_value=None)
        needs = self.tools.depends_on("PT_Red", 1)
        self.assertIn("/Game/Paints/PT_Red depends on 1 package within 1 hop(s)", needs)
        self.assertNotIn("Nothing is saved", needs)
        self.assertNotIn("still references", needs)

    def test_paths_that_must_not_be_printed_are_counted_in_plain_words(self):
        odd = "/Game/Old Stuff/TX_Bad"
        self.unreal.registry.rows.append({"package": "/Game/Paints/PT_Hidden", "name": "PT_Hidden", "class": "Paint", "deps": [odd, "/Game/Old Stuff/TX_Worse"], "tags": {}})
        needs = self.tools.depends_on("/Game/Paints/PT_Hidden", 1)
        self.assertEqual(needs.split("\n")[-1], "It still references 2 packages where nothing is saved (deleted or moved): 2 not shown.")
        self.assertNotIn("Old Stuff", needs)
        users = self.tools.where_used(odd, 1)
        self.assertIn("Nothing is saved at the path asked about: the asset was deleted or moved, or the path is wrong.", users)
        self.assertNotIn("Old Stuff", users)

    def test_an_engine_without_the_package_lookup_hides_nothing(self):
        self.unreal.registry.get_assets_by_package_name = mock.Mock(side_effect=AttributeError("no such call in this engine"))
        self.unreal.registry.rows.append({"package": "/Game/Paints/PT_Faded", "name": "PT_Faded", "class": "Paint", "deps": ["/Game/Tex/TX_Gone"], "tags": {}})
        needs = self.tools.depends_on("/Game/Paints/PT_Faded", 1)
        self.assertIn("1  /Game/Tex/TX_Gone", needs)  # listed as a plain dependency, as before
        self.assertNotIn("Nothing is saved", needs)

    def test_where_used_with_an_unknown_name_says_so(self):
        self.assertEqual(self.tools.where_used("PT_Missing", 2), "No asset named 'PT_Missing' was found in this project.")

    def test_find_tools_and_refresh(self):
        self.assertIn("demo.PaintTools", self.tools.find_tools(CHANGE, 3))
        self.assertIn("Index built", self.tools.refresh())
        self.assertEqual(self.build.call_count, 2)  # built by find_tools, rebuilt by refresh
        self.assertEqual(self.temporary_files(), [])

    def test_only_refresh_is_declared_as_writing(self):
        mode = self.unreal.ToolAccessMode
        self.assertEqual(
            sys.modules["toolset_registry"].modes,
            {"route": mode.READ, "find_tools": mode.READ, "where_used": mode.READ, "depends_on": mode.READ, "refresh": mode.WRITE},
        )

    def test_register_adds_the_toolset(self):
        self.assertTrue(self.unrealcli.register())
        self.assertEqual(sys.modules["toolset_registry"].registered, [self.tools])
        self.unrealcli.unregister()
        self.assertEqual(sys.modules["toolset_registry"].registered, [])


if __name__ == "__main__":
    unittest.main()
