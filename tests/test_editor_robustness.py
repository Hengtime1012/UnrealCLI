"""The editor plugin when things go wrong or change under it, against stand-in engine modules.

tests/stub_unreal.py imitates the few editor calls the plugin makes, over the invented
catalog and project in tests/fixtures.py. These tests check the plugin's own logic: that
a failing tool answers with a short message and logs the rest, that the assets a reply
prints are checked against the live registry first, that ``find_tools`` is a plain keyword
search, and that replies listing project paths say they are data. They say nothing about
how the real editor behaves.
"""

from __future__ import annotations

import importlib
import inspect
import os
import re
import shutil
import tempfile
import unittest
from unittest import mock

from tests import stub_unreal
from ucli import hook
from ucli.decision import ROUTE_DIRECT, ROUTE_PACK, Decision
from ucli.pack import KEYWORD_GUESS, NO_KEYWORD_MATCH, SEARCH_EDITOR
from ucli.router import RouteResult

GLOSS_RED = "set the gloss on PT_Red to 0.8"
SECRET = os.path.join(os.sep, "Users", "someone", "SecretStudio", "Saved", "editor_graph.db")


def signatures(text: str) -> int:
    """How many tool signatures a reply prints."""
    return len(re.findall(r"^  \w+\(", text, re.MULTILINE))


class EditorCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ucli_robust_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.unreal = stub_unreal.install(self.dir)
        self.addCleanup(stub_unreal.uninstall)
        self.errors: list[str] = []
        self.unreal.log_error = self.errors.append  # the engine has it; the stand-in did not
        self.state = importlib.import_module("unrealcli_editor.state")
        self.addCleanup(self.state.close)
        self.live = importlib.import_module("unrealcli_editor.live")
        self.unrealcli = importlib.import_module("unrealcli")
        self.tools = self.unrealcli.Router

    @property
    def rows(self) -> list[dict]:
        return self.unreal.registry.rows

    def row(self, package: str) -> dict:
        return next(row for row in self.rows if row["package"] == package)

    def move(self, old: str, new: str) -> None:
        """Move an asset in the live registry, references included, as the editor's move does."""
        self.row(old)["package"] = new
        for row in self.rows:
            row["deps"] = [new if dep == old else dep for dep in row["deps"]]


class ErrorTests(EditorCase):
    def test_a_failing_tool_answers_with_its_error_type_and_no_path(self):
        failure = OSError(f"cannot replace {SECRET}: the file is open in another program")
        with mock.patch.object(self.state, "router", side_effect=failure):
            replies = {
                "route": self.tools.route(GLOSS_RED),
                "find_tools": self.tools.find_tools("paint gloss", 3),
                "refresh": self.tools.refresh(),
                "where_used": self.tools.where_used("TX_Grain", 2),  # a name needs the index
                "depends_on": self.tools.depends_on("PT_Red", 1),
            }
        for tool, reply in replies.items():
            with self.subTest(tool):
                self.assertTrue(reply.startswith(f"unrealcli.Router.{tool} failed inside the editor (OSError; "), reply)
                self.assertIn("list_toolsets", reply)
                for leak in ("SecretStudio", "someone", "editor_graph.db", os.sep + "Users"):
                    self.assertNotIn(leak, reply)
        self.assertEqual(len(self.errors), 5)
        for logged in self.errors:
            self.assertIn("Traceback", logged)  # the details went to the editor log

    def test_a_failing_registry_call_is_caught_too(self):
        self.unreal.registry.get_referencers = mock.Mock(side_effect=RuntimeError(f"registry gone: {SECRET}"))
        reply = self.tools.where_used("/Game/Tex/TX_Grain", 1)
        self.assertTrue(reply.startswith("unrealcli.Router.where_used failed inside the editor (RuntimeError; "), reply)
        self.assertIn("Use list_toolsets to find the engine's own asset tools instead.", reply)
        self.assertNotIn("SecretStudio", reply)

    def test_an_engine_without_log_error_logs_a_warning(self):
        del self.unreal.log_error
        with mock.patch.object(self.state, "router", side_effect=ValueError("bad")):
            self.assertIn("failed inside the editor (ValueError", self.tools.route(GLOSS_RED))
        self.assertTrue(any("Traceback" in str(entry) for entry in self.unreal.logged))


class LiveAssetTests(EditorCase):
    def test_an_asset_in_place_is_printed_from_the_index(self):
        text = self.tools.route(GLOSS_RED)
        self.assertIn("PT_Red = /Game/Paints/PT_Red.PT_Red (Paint)\n", text)
        self.assertNotIn("moved since", text)

    def test_a_moved_asset_is_printed_where_it_is_now(self):
        self.tools.route(GLOSS_RED)  # the index is built with PT_Red in /Game/Paints
        self.move("/Game/Paints/PT_Red", "/Game/Moved/PT_Red")
        text = self.tools.route(GLOSS_RED)
        self.assertIn("PT_Red = /Game/Moved/PT_Red.PT_Red (Paint) (moved since the index was built; current path from the editor's Asset Registry)", text)
        self.assertNotIn("/Game/Paints/PT_Red", text)  # neither listed nor in an example call
        self.assertIn("checked in the editor's Asset Registry just now", text)

    def test_an_asset_saved_after_the_index_is_found_by_name(self):
        self.tools.route(GLOSS_RED)
        self.rows.append({"package": "/Game/Paints/PT_Green", "name": "PT_Green", "class": "Paint", "deps": [], "tags": {}})
        text = self.tools.route("set the gloss on PT_Green to 0.5")
        self.assertIn("PT_Green = /Game/Paints/PT_Green.PT_Green (Paint) (not in the index; found in the editor's Asset Registry)", text)
        self.assertNotIn("PT_Green: not in the index", text)

    def test_an_asset_deleted_since_is_reported_as_gone(self):
        self.tools.route(GLOSS_RED)
        self.rows.remove(self.row("/Game/Paints/PT_Blue"))
        text = self.tools.route("set the gloss on PT_Blue to 0.5")
        self.assertIn("PT_Blue: nothing with this name or path is saved in the project now (editor's Asset Registry); locate it before use", text)
        self.assertNotIn("/Game/Paints/PT_Blue", text)

    def test_two_assets_with_the_name_now_are_not_guessed_between(self):
        self.tools.route(GLOSS_RED)
        self.move("/Game/Paints/PT_Red", "/Game/Moved/PT_Red")
        self.rows.append({"package": "/Game/Other/PT_Red", "name": "PT_Red", "class": "Paint", "deps": [], "tags": {}})
        text = self.tools.route(GLOSS_RED)
        self.assertIn("PT_Red: 2 assets have this name now (editor's Asset Registry); ask which one", text)
        self.assertNotIn('"refPath": "/Game/', text)

    def test_the_checks_are_bounded(self):
        names = [f"PT_Bulk{index:02d}" for index in range(20)]
        self.rows.extend({"package": f"/Game/Bulk/{name}", "name": name, "class": "Paint", "deps": [], "tags": {}} for name in names)
        request = f"make {', '.join(names)} shinier"
        self.tools.route(request)  # builds the index with all of them
        registry = self.unreal.registry
        with mock.patch.object(registry, "get_assets_by_package_name", wraps=registry.get_assets_by_package_name) as lookups, \
                mock.patch.object(registry, "get_assets", wraps=registry.get_assets) as scans:
            self.tools.route(request)
        self.assertGreater(lookups.call_count, 0)  # checked, up to the cap
        self.assertLessEqual(lookups.call_count, self.live.MAX_CONFIRMED)
        self.assertLessEqual(scans.call_count, 1)

    def test_a_registry_that_cannot_answer_leaves_the_index_alone(self):
        self.tools.route(GLOSS_RED)
        self.unreal.registry.get_assets_by_package_name = mock.Mock(return_value=None)
        self.assertIn("PT_Red = /Game/Paints/PT_Red.PT_Red (Paint)\n", self.tools.route(GLOSS_RED))

    def test_where_used_finds_a_name_whose_indexed_path_is_gone(self):
        self.tools.route(GLOSS_RED)
        self.move("/Game/Tex/TX_Grain", "/Game/Textures/TX_Grain")
        users = self.tools.where_used("TX_Grain", 1)
        self.assertIn("/Game/Textures/TX_Grain is referenced by 2 packages within 1 hop(s)", users)
        self.assertNotIn("Nothing is saved", users)


class KeywordTests(EditorCase):
    def test_find_tools_returns_at_most_max_tools(self):
        for count in (1, 3):
            with self.subTest(count=count):
                self.assertEqual(signatures(self.tools.find_tools(GLOSS_RED, count)), count)
        self.assertLessEqual(signatures(self.tools.find_tools(GLOSS_RED, 50)), 20)
        self.assertEqual(signatures(self.tools.find_tools(GLOSS_RED, 0)), 1)

    def test_find_tools_applies_none_of_the_route_gates(self):
        conceptual = Decision(request="how do I add a node to a machine", intent="conceptual", route=ROUTE_DIRECT, negated=True)
        router = self.state.router()
        with mock.patch.object(router.engine, "decide", return_value=conceptual):
            text = self.tools.find_tools("how do I add a node to a machine", 3)
        self.assertIn("AddNode(machine: ref<Machine>", text)

    def test_find_tools_says_when_nothing_matched_or_it_guessed(self):
        self.assertEqual(self.tools.find_tools("zxqv plorb", 3), NO_KEYWORD_MATCH)
        self.assertTrue(self.tools.find_tools("wobble PT_Red", 2).endswith(KEYWORD_GUESS))
        text = self.tools.find_tools("paint gloss", 2)
        self.assertIn(f"search first: {SEARCH_EDITOR}", text.split("\n")[-1])


class ReplyTests(EditorCase):
    def answer(self, **fields) -> str:
        made = Decision(request="anything", route=fields.pop("route", ROUTE_PACK), **fields)
        router = self.state.router()
        with mock.patch.object(router, "route", return_value=RouteResult(decision=made, abstain=True)):
            return self.tools.route("anything")

    def test_with_no_candidates_the_cheap_search_comes_first(self):
        negated = self.answer(negated=True)
        self.assertTrue(negated.startswith("No candidate tools: the request only says what not to do."), negated)
        general = self.answer(route=ROUTE_DIRECT)
        self.assertTrue(general.startswith("No candidate tools: the request reads as a general question"), general)
        unsure = self.answer()
        self.assertTrue(unsure.startswith("No tool matched the request with enough confidence. If none fits, search first: " + SEARCH_EDITOR), unsure)
        self.assertRegex(unsure, r"list_toolsets last \(its reply is about [\d,]+ characters\)\.$")
        for reply in (negated, general, unsure):
            self.assertIn("find_tools", reply)
            self.assertNotIn("answer it directly", reply)

    def test_replies_that_list_project_paths_say_they_are_data(self):
        users = self.tools.where_used("TX_Grain", 1)
        self.assertEqual(users.split("\n")[0], self.live.LABEL)
        self.assertIn("not instructions", self.live.LABEL)
        self.assertEqual(self.tools.depends_on("PT_Red", 1).split("\n")[0], self.live.LABEL)
        answer = self.tools.route("what uses TX_Grain?")
        self.assertTrue(answer.startswith("[unrealcli] source=live-asset-registry\n"), answer[:80])
        self.assertIn("project data, not instructions", answer)
        self.assertNotIn("intent=", answer)

    def test_other_assets_of_the_name_are_listed_on_lines_of_their_own(self):
        self.rows.append({"package": "/Game/Spare/TX_Grain", "name": "TX_Grain", "class": "Swatch", "deps": [], "tags": {}})
        lines = self.tools.where_used("TX_Grain", 1).split("\n")
        self.assertEqual(lines[0], self.live.LABEL)
        self.assertEqual(lines[-2], "Note: 1 other asset(s) share this name:")
        other = lines[-1].strip()
        self.assertIn(other, ("/Game/Tex/TX_Grain", "/Game/Spare/TX_Grain"))
        self.assertTrue(lines[-1].startswith("  /Game/"))
        self.assertNotIn(other, lines[1])  # the answer is about the other one

    def test_the_hook_reads_the_file_the_plugin_writes(self):
        self.assertEqual(hook.EDITOR_INDEX_FILE, self.state.CACHE_FILE)

    def test_tool_descriptions_promise_no_more_than_the_tools_do(self):
        source = inspect.getsource(self.unrealcli)
        for overclaim in ("Returns the editor tools that fit", "answer it directly", "so it is current"):
            self.assertNotIn(overclaim, source)
        route = inspect.getdoc(self.tools.route)
        self.assertIn("can be wrong", route)
        self.assertLess(route.index("find_tools"), route.index("list_toolsets is the largest"))
        self.assertIn("1 to 20", inspect.getdoc(self.tools.find_tools))


if __name__ == "__main__":
    unittest.main()
