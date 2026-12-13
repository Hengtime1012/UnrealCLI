"""Guards in the decision engine and the router (review findings 3, 4 and 5).

* An instruction whose verb the vocabulary does not know is not read as a question.
* A request in another Latin-script language gets no pack, like one in another script.
* A request pasted two hundred times, or a run of text shaped like a name, cannot take over.
* Retrieval confidence tells toolsets apart by their full name, ignores reasons any object
  would give, and reads the first tool's own score and its lead over another toolset.
"""

import unittest

from tests import fixtures
from ucli.decision import MAX_NAME_CHARS, MAX_PATH_CHARS
from ucli.graph import Graph
from ucli.graph.build import build_from_snapshot
from ucli.router import MAX_TERM_WEIGHT, RankedTool, Router

TONE = {"type": "object", "title": "Tone", "properties": {"r": {"type": "number"}, "g": {"type": "number"}, "b": {"type": "number"}}}


def build(snapshot=None):
    graph = Graph()
    build_from_snapshot(graph, snapshot or fixtures.snapshot(), fixtures.lexicon())
    return graph, Router(graph, fixtures.lexicon())


def with_tint_reader():
    """The fixture catalog with a reader next to SetTone, the two described in the same words."""
    snapshot = fixtures.snapshot()
    paint = next(toolset for toolset in snapshot["toolsets"] if toolset["name"] == "demo.PaintTools")
    for entry in paint["tools"]:
        if entry["name"] == "demo.PaintTools.SetTone":
            entry["description"] = "Sets the tint of a paint to a new tint."
    paint["tools"].append(fixtures.tool("demo.PaintTools", "GetTone", "Reads the tint of a paint.", {"paint": fixtures.ref("/Script/Demo.Paint")}, ["paint"], "read", TONE))
    return snapshot


class GraphCase(unittest.TestCase):
    snapshot = None

    @classmethod
    def setUpClass(cls):
        cls.graph, cls.router = build(cls.snapshot() if cls.snapshot else None)
        cls.addClassCleanup(cls.graph.close)


class UnknownVerbTests(GraphCase):
    """Finding 3: "Tint MI_Rock red" put GetVectorParameter above SetVectorParameter."""

    snapshot = staticmethod(with_tint_reader)

    def positions(self, request):
        names = [tool.node.name for tool in self.router.rank(self.router.engine.decide(request))]
        return names.index("SetTone"), names.index("GetTone")

    def test_an_instruction_with_an_unknown_verb_does_not_prefer_read_tools(self):
        self.assertEqual(self.router.engine.decide("Tint PT_Red crimson").access, "any")
        setter, reader = self.positions("Tint PT_Red crimson")
        self.assertLess(setter, reader)

    def test_questions_and_reading_words_still_prefer_read_tools(self):
        for request in ("what tint does PT_Red have?", "check the tint on PT_Red", "get the tint of PT_Red"):
            with self.subTest(request):
                self.assertEqual(self.router.engine.decide(request).access, "read")
        setter, reader = self.positions("what tint does PT_Red have?")
        self.assertLess(reader, setter)


class LanguageTests(GraphCase):
    """Finding 4: German or Spanish passed the non-ASCII test and got a pack."""

    def test_latin_script_requests_in_other_languages_get_no_pack(self):
        for request in (
            "Cambia el tono de PT_Red a rojo para la escena",
            "Change la couleur du PT_Red pour le rendre plus brillant",
            "Setze die Farbe des PT_Red auf rot und mach ihn glänzend",
            "Cambia il colore del PT_Red in rosso per la scena",
            "Mude a cor da PT_Red para vermelho e não deixe brilhar",
        ):
            with self.subTest(request):
                decision = self.router.engine.decide(request)
                self.assertTrue(decision.non_english)
                self.assertLessEqual(decision.confidence, 0.2)
                self.assertEqual(self.router.route(request, assume_unreal=True).pack, "")

    def test_english_with_words_that_look_foreign_stays_english(self):
        for request in (
            "set the gloss on PT_Red to 0.8",
            "rename the prop to 'La Casa de Papel'",  # a quoted name is not the request's language
            "un-hide the props and de-select them",
            "press Del to delete the prop",
            "add a LOS check to the MIT licensed machine",
            "Crea un PT_Red",  # too short to tell: read as English
        ):
            with self.subTest(request):
                self.assertFalse(self.router.engine.decide(request).non_english)
        self.assertTrue(self.router.route("set the gloss on PT_Red to 0.8").pack)

    def test_other_scripts_are_still_caught(self):
        self.assertTrue(self.router.engine.decide("赤いペイントを作成して").non_english)


class SizeGuardTests(GraphCase):
    """Finding 4: repetition grew a word's weight without limit; a name had no length limit."""

    def test_a_repeated_request_keeps_its_weights_and_its_tool(self):
        request = "set the gloss on PT_Red to 0.8"
        repeated = " ".join([request] * 200)
        weights = self.router._query_terms(self.router.engine.decide(repeated))
        self.assertLessEqual(max(weights.values()), MAX_TERM_WEIGHT + self.router.config.w_head)
        self.assertEqual(self.router.route(repeated).tools[0].node.name, self.router.route(request).tools[0].node.name)

    def test_a_run_of_text_shaped_like_a_name_is_no_name(self):
        self.assertEqual(self.router.engine.decide("open " + "PT_" * 1000 + "Red").entities, [])
        longest = "PT_" + "A" * (MAX_NAME_CHARS - 3)
        self.assertEqual([entity.text for entity in self.router.engine.decide(f"open {longest}").entities], [longest])
        self.assertEqual(self.router.engine.decide(f"open {longest}B").entities, [])
        path = "/Game/" + "/".join(["Folder"] * 40)
        self.assertGreater(len(path), MAX_PATH_CHARS)
        self.assertEqual(self.router.engine.decide(f"open {path}").entities, [])


class ConfidenceTests(GraphCase):
    """Finding 5: the confidence separated pack hits from misses about as well as chance."""

    def ranking(self, names, scores, why=("text 0.90", "domain paint")):
        return [RankedTool(self.graph.node("tool", name), score, "primary", list(why)) for name, score in zip(names, scores)]

    def test_toolsets_are_told_apart_by_their_full_name(self):
        # Every fixture toolset starts with "demo.": by the first part of the name they all agreed.
        lead = ["demo.PaintTools.SetFinish", "demo.GraphTools.AddNode"]
        scores = [3.0, 3.0, 2.0, 1.5, 1.0]
        same = self.ranking(lead + ["demo.PaintTools.SetTone", "demo.PaintTools.GetFinish", "demo.PaintTools.ListFinishes"], scores)
        mixed = self.ranking(lead + ["demo.StageTools.MoveProp", "demo.LibraryTools.FindAssets", "demo.GraphSubsystem.ConnectNodes"], scores)
        self.assertGreater(self.router._retrieval_confidence(same), self.router._retrieval_confidence(mixed))

    def test_a_class_every_object_has_is_no_evidence(self):
        names = ["demo.PaintTools.SetFinish", "demo.PaintTools.SetTone", "demo.PaintTools.GetFinish"]
        hub = self.ranking(names, [3.0, 2.0, 1.0], why=("text 0.90", "toolset works on Object"))
        specific = self.ranking(names, [3.0, 2.0, 1.0], why=("text 0.90", "takes Paint"))
        self.assertGreater(self.router._retrieval_confidence(specific), self.router._retrieval_confidence(hub))

    def test_the_first_tools_own_score_and_its_lead_count(self):
        names = ["demo.PaintTools.SetFinish", "demo.GraphTools.AddNode", "demo.PaintTools.SetTone"]
        confidence = self.router._retrieval_confidence
        strong = confidence(self.ranking(names, [4.0, 2.0, 1.0]))
        self.assertGreater(strong, confidence(self.ranking(names, [2.0, 1.0, 0.5])))  # the same shape at half the score
        self.assertGreater(strong, confidence(self.ranking(names, [4.0, 3.9, 1.0])))  # another toolset right behind
        self.assertLessEqual(strong, 1.0)
        self.assertEqual(confidence([]), 0.0)


if __name__ == "__main__":
    unittest.main()
