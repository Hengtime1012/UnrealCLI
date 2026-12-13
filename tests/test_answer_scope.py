"""Graph answers keep to the kind of asset and the folder a question names.

Review findings 1 and 2. "List unused textures" listed unused assets of every kind,
"which materials does X use" listed everything X uses, and a lookup scoped to a folder
("how many textures under /Game/Characters") never reached the graph at all. Questions
are asked through ``Router.route()``, the way the pipeline asks them. The fixture
vocabulary ties few words to the editor, so the router is told the request is about it.
"""

import unittest

from tests import fixtures
from ucli.decision import ROUTE_GRAPH, ROUTE_PACK
from ucli.graph import Graph, query
from ucli.graph.build import build_from_snapshot
from ucli.lexicon import Lexicon, Operation, phrase_key
from ucli.router import Router


def lexicon():
    """The fixture vocabulary with three more kinds of asset, and the shipped "what does X use" situation."""
    lex = fixtures.lexicon()
    extra = [(phrase_key(noun), name) for noun, name in {"swatch": "Swatch", "blueprint": "Blueprint", "level": "World"}.items()]
    lex.asset_nouns = sorted(lex.asset_nouns + extra, key=lambda item: -len(item[0]))
    lex.operations["depends_on"] = Operation("depends_on", "lists what an asset depends on", Lexicon.load().operations["depends_on"].patterns, [])
    return lex


def row(package, class_name, deps=()):
    return {"package": package, "name": package.rsplit("/", 1)[-1], "class": class_name, "deps": list(deps), "tags": {}}


def build():
    snapshot = fixtures.snapshot()
    snapshot["assets"] += [
        # One asset of each kind: a paint, a swatch and a Blueprint.
        row("/Game/Machines/MC_Mixer", "Machine", ["/Game/Paints/PT_Red", "/Game/Tex/TX_Grain", "/Game/Props/BP_Lamp"]),
        # A kind of asset inside a name is no kind asked for.
        row("/Game/Machines/MC_PaintMixer", "Machine", ["/Game/Paints/PT_Blue", "/Game/Tex/TX_Grain"]),
    ]
    graph = Graph()
    build_from_snapshot(graph, snapshot, lexicon())
    return graph, Router(graph, lexicon())


class ScopeCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.router = build()
        cls.addClassCleanup(cls.graph.close)

    def route(self, request):
        return self.router.route(request, assume_unreal=True)

    def routed(self, request):
        result = self.route(request)
        self.assertIsNotNone(result.answer, f"{request!r} was not answered from the graph: {result.decision.reasons}")
        return result.answer

    def declined(self, request):
        """Sent to the graph, which declines: the request falls back to the tools."""
        result = self.route(request)
        self.assertIsNone(result.answer, request)
        self.assertEqual(result.decision.route, ROUTE_PACK)
        self.assertTrue(result.tools, request)


class UnusedListTests(ScopeCase):
    def test_an_unused_wording_before_the_kind_keeps_the_list_to_that_kind(self):
        # "unused" before the kind used to read as a qualifier, so the list covered every kind.
        for request in ("list unused swatches", "show me the unused swatches", "list orphaned swatches", "which swatches are unused"):
            with self.subTest(request):
                answer = self.routed(request)
                self.assertEqual((answer.kind, answer.data["class"], answer.data["assets"]), ("unused", "Swatch", ["/Game/Tex/TX_Unused"]))
        self.assertEqual(self.routed("list the unused paints").data["assets"], ["/Game/Paints/PT_Lacquer"])  # a GlossyPaint is a Paint

    def test_no_kind_still_lists_every_unused_asset(self):
        answer = self.routed("which assets are unused?")
        self.assertEqual(answer.data["class"], "")
        self.assertIn("/Game/Tex/TX_Unused", answer.data["assets"])
        self.assertIn("/Game/Machines/MC_Crane", answer.data["assets"])

    def test_a_kind_the_rules_cannot_pin_down_is_not_answered_with_every_kind(self):
        self.declined("list the shiny unused paints")  # a qualifier the rules do not know
        self.declined("which unused paints and swatches are there")  # two kinds


class ReferenceScopeTests(ScopeCase):
    def test_dependencies_keep_to_the_kind_asked_for(self):
        cases = {
            "which swatches does MC_Mixer use?": "MC_Mixer depends on 1 Swatch asset directly: TX_Grain. It also depends directly on 1 Paint asset, 1 PropBlueprint asset.",
            "which paints does MC_Mixer use?": "MC_Mixer depends on 1 Paint asset directly: PT_Red. It also depends directly on 1 PropBlueprint asset, 1 Swatch asset.",
            "which blueprints does MC_Mixer use?": "MC_Mixer depends on 1 Blueprint asset directly: BP_Lamp. It also depends directly on 1 Paint asset, 1 Swatch asset.",
        }
        for request, text in cases.items():
            with self.subTest(request):
                answer = self.routed(request)
                self.assertEqual((answer.kind, answer.text), ("dependencies", text))
        self.assertEqual(self.routed("which swatches does MC_Mixer use?").data["direct"], ["/Game/Tex/TX_Grain"])
        # Without a kind, everything it uses.
        self.assertEqual(self.routed("what does MC_Mixer use?").text, "MC_Mixer depends on 3 assets directly: PT_Red, BP_Lamp, TX_Grain.")

    def test_none_of_the_kind_is_not_read_as_no_dependencies(self):
        answer = self.routed("which machines does MC_Mixer use?")
        self.assertEqual(answer.text, "MC_Mixer depends directly on no Machine assets, only on 1 Paint asset, 1 PropBlueprint asset, 1 Swatch asset.")
        self.assertEqual(answer.data["direct"], [])

    def test_referencers_keep_to_the_kind_asked_for(self):
        answer = self.routed("which machines use PT_Red?")
        self.assertEqual(answer.text, "PT_Red is referenced by 2 Machine assets directly: MC_Crane, MC_Mixer. It is also referenced directly by 1 PropBlueprint asset.")
        self.assertEqual(answer.data["direct"], ["/Game/Machines/MC_Crane", "/Game/Machines/MC_Mixer"])
        # Placed actors are told apart, counted per level.
        self.assertEqual(
            self.routed("which machines use BP_Lamp?").text,
            "BP_Lamp is referenced by 1 Machine asset directly: MC_Mixer. It is also referenced directly by 1 PropBlueprint asset, 1 World asset; and 1 placed actor in Main.",
        )

    def test_a_kind_word_that_describes_a_name_narrows_nothing(self):
        # Next to a name of that kind, or one of the words a name was matched from.
        self.assertEqual(self.routed("what does the machine MC_Mixer use?").text, "MC_Mixer depends on 3 assets directly: PT_Red, BP_Lamp, TX_Grain.")
        self.assertEqual(self.routed("what uses the paint PT_Red?").data["direct"], ["/Game/Machines/MC_Crane", "/Game/Machines/MC_Mixer", "/Game/Props/BP_Lamp"])
        self.assertEqual(self.routed("what uses the tall lamp blueprint?").text, "BP_TallLamp is referenced directly by 1 placed actor in Main.")
        # A kind spelled inside a name is part of the name.
        self.assertEqual(self.routed("what does MC_PaintMixer use?").text, "MC_PaintMixer depends on 2 assets directly: PT_Blue, TX_Grain.")

    def test_a_kind_the_rules_cannot_pin_down_sends_the_question_to_the_tools(self):
        self.declined("which shiny paints does MC_Mixer use?")
        self.declined("which paints and swatches does MC_Mixer use?")

    def test_a_folder_in_the_question_scopes_the_answer_too(self):
        answer = self.routed("which assets under /Game/Tex does MC_Mixer use?")
        self.assertEqual(answer.text, "MC_Mixer depends on 1 asset under /Game/Tex/ directly: TX_Grain. It also depends directly on 1 Paint asset, 1 PropBlueprint asset.")


class FolderTests(ScopeCase):
    def test_a_path_that_holds_assets_is_a_folder(self):
        entities = {entity.text: entity for entity in self.router.engine.decide("compare /Game/Paints, /Game/Pain, /Engine/Basic and /Game/Paints/PT_Red").entities}
        self.assertTrue(entities["/Game/Paints"].folder)
        self.assertFalse(entities["/Game/Pain"].folder)  # only the start of a folder's name
        self.assertFalse(entities["/Engine/Basic"].folder)  # holds only engine content other assets reference
        self.assertEqual((entities["/Game/Paints/PT_Red"].folder, entities["/Game/Paints/PT_Red"].resolved), (False, ["/Game/Paints/PT_Red"]))
        self.assertFalse(query.is_folder(self.graph, "/Game"))

    def test_a_lookup_scoped_to_a_folder_is_answered_from_the_graph(self):
        result = self.route("how many paints under /Game/Paints")
        self.assertEqual(result.decision.route, ROUTE_GRAPH)
        self.assertEqual(result.answer.text, "3 Paint assets under /Game/Paints/: PT_Blue, PT_Lacquer, PT_Red.")
        self.assertEqual(self.routed("list unused swatches in /Game/Tex").data["assets"], ["/Game/Tex/TX_Unused"])

    def test_a_path_the_index_knows_nothing_under_still_goes_to_the_tools(self):
        result = self.route("how many paints under /Game/Nope")
        self.assertEqual(result.decision.route, ROUTE_PACK)
        self.assertIsNone(result.answer)

    def test_a_folder_asked_about_on_its_own(self):
        self.assertEqual(self.routed("does /Game/Paints exist?").text, "3 assets under /Game/Paints/: 2 Paint, 1 GlossyPaint.")
        self.assertEqual(self.routed("is there a swatch in /Game/Tex?").text, "2 Swatch assets under /Game/Tex/: TX_Grain, TX_Unused.")

    def test_a_name_next_to_a_folder_is_the_one_answered(self):
        answer = self.routed("is there a PT_Nope under /Game/Paints?")
        self.assertEqual((answer.kind, answer.text), ("missing", "PT_Nope is not in the project index."))


if __name__ == "__main__":
    unittest.main()
