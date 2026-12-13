"""Questions about what uses what: Decision.lookup, and the answers the project index gives.

The decision says which relation is asked about, of which thing (the one being used, not
the level it is asked about), limited to which kind, how deep and in which level. The
snapshot answer keeps to all of that, counts placed actors per level, and says where it
comes from and how old it is. Everything runs on the invented project of tests/fixtures.py
plus a paint that derives from another, a second level and labeled actors.
"""

from __future__ import annotations

import unittest

from tests import fixtures
from ucli.answers import answer_lookup
from ucli.decision import LOOKUP_DEEP_HOPS
from ucli.graph.build import build_from_snapshot
from ucli.graph.store import Graph
from ucli.lexicon import Lexicon, Operation, phrase_key
from ucli.router import Router

ACTORS = "/Game/__ExternalActors__/Stages"


def lexicon(with_own_tools: bool = False) -> Lexicon:
    """The fixture vocabulary with more kinds of asset and the shipped situations."""
    lex = fixtures.lexicon()
    extra = [(phrase_key(noun), name) for noun, name in {"swatch": "Swatch", "blueprint": "Blueprint", "level": "World"}.items()]
    lex.asset_nouns = sorted(lex.asset_nouns + extra, key=lambda item: -len(item[0]))
    shipped = Lexicon.load().operations
    lex.operations["depends_on"] = Operation("depends_on", "lists what an asset depends on", shipped["depends_on"].patterns, ["demo.LibraryTools.GetReferencers"], [["demo.LibraryTools.GetReferencers"]])
    lex.operations["level_contents"] = Operation("level_contents", "lists the props on the stage", shipped["level_contents"].patterns, ["demo.StageTools.ListProps"], [["demo.StageTools.ListProps"]])
    where = [["unrealcli.Router.where_used", "demo.LibraryTools.GetReferencers"]] if with_own_tools else [["demo.LibraryTools.GetReferencers"]]
    lex.operations["where_used"] = Operation("where_used", "lists what references an asset, live", shipped["where_used"].patterns, [name for step in where for name in step], where)
    return lex


def row(package, class_name, deps=()):
    return {"package": package, "name": package.rsplit("/", 1)[-1], "class": class_name, "deps": list(deps), "tags": {}}


def build(with_own_tools: bool = False) -> tuple[Graph, Router]:
    snapshot = fixtures.snapshot()
    snapshot["assets"] += [
        row("/Game/Paints/PT_Coat", "Paint", ["/Game/Paints/PT_Red"]),  # a paint over a paint over the swatch
        row("/Game/Stages/Yard", "World", ["/Game/Props/BP_Lamp", f"{ACTORS}/Yard/0/EF/LAMP3"]),
        row(f"{ACTORS}/Yard/0/EF/LAMP3", "Prop", ["/Game/Stages/Yard", "/Game/Props/BP_Lamp"]),
    ]
    if with_own_tools:
        snapshot["toolsets"].append({
            "name": "unrealcli.Router", "version": "1.0", "description": "The router's own tools.",
            "tools": [fixtures.tool("unrealcli.Router", "where_used", "Lists what references an asset.", {"asset": {"type": "string"}, "depth": {"type": "integer", "default": 1}}, ["asset"], "read")],
        })
    graph = Graph()
    build_from_snapshot(graph, snapshot, lexicon(with_own_tools))
    for package, label, level in ((f"{ACTORS}/Main/0/AB/LAMP1", "Lamp_Hall", "Main"), (f"{ACTORS}/Main/0/CD/LAMP2", "Lamp_Tall", "Main"), (f"{ACTORS}/Yard/0/EF/LAMP3", "Lamp_Yard", "Yard")):
        node = graph.node("actor", package)
        graph.add_node("actor", package, label, {**node.data, "label": label, "path": f"/Game/Stages/{level}.{level}:PersistentLevel.{label}"})
    graph.commit()
    return graph, Router(graph, lexicon(with_own_tools))


class LookupCase(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.router = build()
        cls.addClassCleanup(cls.graph.close)

    def lookup(self, request):
        return self.router.engine.decide(request).lookup

    def answer(self, request):
        return answer_lookup(self.graph, self.router.lexicon, self.router.engine.decide(request))


class RelationWordingTests(LookupCase):
    def test_the_shape_of_a_lookup(self):
        self.assertEqual(
            self.lookup("what uses TX_Grain?"),
            {"relation": "referencers", "subject": "TX_Grain", "subject_paths": ["/Game/Tex/TX_Grain"], "kind": "", "depth": 1, "count": False, "level": ""},
        )

    def test_who_uses_it_and_what_it_uses(self):
        cases = {
            "what uses TX_Grain?": ("referencers", "TX_Grain"),
            "does anything reference PT_Lacquer?": ("referencers", "PT_Lacquer"),
            "is PT_Red used by anything?": ("referencers", "PT_Red"),
            "where is PT_Red referenced?": ("referencers", "PT_Red"),
            "what depends on BP_Lamp?": ("referencers", "BP_Lamp"),
            "what does BP_Lamp depend on?": ("dependencies", "BP_Lamp"),
            "what does MC_Crane use?": ("dependencies", "MC_Crane"),
            "list the swatches used by PT_Red": ("dependencies", "PT_Red"),
            "what are the dependencies of BP_Lamp?": ("dependencies", "BP_Lamp"),
            "which paints reference TX_Grain?": ("referencers", "TX_Grain"),
        }
        for request, (relation, subject) in cases.items():
            with self.subTest(request):
                found = self.lookup(request)
                self.assertIsNotNone(found)
                self.assertEqual((found["relation"], found["subject"]), (relation, subject))

    def test_parents_and_children_are_what_derives_from_the_thing_named(self):
        for request in (
            "how many paints have PT_Red as their base paint?",
            "which blueprints are derived from BP_Lamp?",
            "what are the children of BP_Lamp?",
            "list the instances of PT_Red",
        ):
            with self.subTest(request):
                found = self.lookup(request)
                self.assertEqual(found["relation"], "referencers")
                self.assertIn(found["subject"], ("PT_Red", "BP_Lamp"))

    def test_the_kind_the_answer_keeps_to(self):
        self.assertEqual(self.lookup("which paints reference TX_Grain?")["kind"], "Paint")
        self.assertEqual(self.lookup("which swatches does PT_Red use?")["kind"], "Swatch")
        self.assertEqual(self.lookup("which blueprints are derived from BP_Lamp?")["kind"], "Blueprint")
        # A kind that says what the parent is ("as their base swatch") is not the kind asked for.
        self.assertEqual(self.lookup("how many paints have TX_Grain as their base swatch?")["kind"], "Paint")
        # A kind written next to a name describes that name.
        self.assertEqual(self.lookup("what uses the swatch TX_Grain?")["kind"], "")
        self.assertEqual(self.lookup("how many actors use BP_Lamp?")["kind"], "Actor")

    def test_depth_and_count(self):
        direct = self.lookup("how many paints use TX_Grain directly?")
        self.assertEqual((direct["depth"], direct["count"]), (1, True))
        for request in (
            "how many paints have TX_Grain as their base swatch, directly or through another paint?",
            "what uses TX_Grain indirectly?",
            "what uses TX_Grain anywhere down the chain?",
            "can I delete TX_Grain safely?",
        ):
            with self.subTest(request):
                self.assertEqual(self.lookup(request)["depth"], LOOKUP_DEEP_HOPS)
        self.assertFalse(self.lookup("what uses TX_Grain?")["count"])

    def test_the_level_is_where_to_look_not_what_is_used(self):
        found = self.lookup("How many actors in the Main level use BP_Lamp?")
        self.assertEqual((found["subject"], found["level"], found["kind"], found["count"]), ("BP_Lamp", "/Game/Stages/Main", "Actor", True))
        self.assertEqual(self.lookup("how many actors use BP_Lamp in Yard?")["level"], "/Game/Stages/Yard")
        # With no level asked about, and when the level is all the question names, it is the subject.
        self.assertEqual(self.lookup("how many actors use BP_Lamp?")["level"], "")
        self.assertEqual(self.lookup("what uses the Main level?")["subject"], "Main")

    def test_the_live_check_follows_the_relation(self):
        decision = self.router.engine.decide("How many actors in the Main level use BP_Lamp?")
        self.assertIn("where_used", decision.operations)
        self.assertNotIn("depends_on", decision.operations)
        self.assertIn("level_contents", decision.operations)
        decision = self.router.engine.decide("what does BP_Lamp depend on?")
        self.assertIn("depends_on", decision.operations)
        self.assertNotIn("where_used", decision.operations)

    def test_a_change_is_no_question(self):
        for request in ("make BP_Lamp use PT_Blue", "replace PT_Red with PT_Blue everywhere it is used", "set the gloss on PT_Red to 0.8"):
            with self.subTest(request):
                self.assertIsNone(self.lookup(request))


class RelationAnswerTests(LookupCase):
    def test_placed_actors_are_counted_in_the_level_asked_about(self):
        answer = self.answer("How many actors in the Main level use BP_Lamp?")
        self.assertEqual(answer.kind, "placed")
        self.assertEqual(answer.text, "1 placed actor in Main uses BP_Lamp directly. Their labels: Lamp_Hall. Another 1 in other levels.")
        self.assertEqual((answer.data["count"], answer.data["elsewhere"]), (1, 1))

    def test_through_others_follows_the_chain(self):
        # Lamp_Tall is placed from BP_TallLamp, which derives from BP_Lamp.
        answer = self.answer("How many actors in Main use BP_Lamp, directly or through others?")
        self.assertTrue(answer.text.startswith(f"2 placed actors in Main use BP_Lamp directly or through others (up to {LOOKUP_DEEP_HOPS} hops)."), answer.text)
        self.assertIn("Lamp_Hall, Lamp_Tall", answer.text)

    def test_every_level_when_none_is_named(self):
        self.assertEqual(self.answer("how many actors use BP_Lamp?").text, "2 placed actors: 1 in Main, 1 in Yard use BP_Lamp directly.")

    def test_a_kind_kept_to_at_every_depth_with_the_total(self):
        answer = self.answer("How many paints have TX_Grain as their base swatch, directly or through another paint?")
        self.assertIn("TX_Grain is referenced by 2 Paint assets directly: PT_Blue, PT_Red.", answer.text)
        self.assertIn("1 more Paint asset: PT_Coat", answer.text)
        self.assertTrue(answer.text.endswith("In all: 3 Paint assets (2 direct, 1 through others)."), answer.text)
        self.assertEqual(sorted(answer.data["all"]), ["/Game/Paints/PT_Blue", "/Game/Paints/PT_Coat", "/Game/Paints/PT_Red"])

    def test_the_wrong_subject_is_never_answered_for(self):
        # The level is known, the thing used is not: no answer about what uses the level.
        result = self.router.route("how many actors in Main use PT_Missing?", assume_unreal=True)
        if result.answer is not None:
            self.assertNotIn("references Main", result.answer.text)
            self.assertNotIn("Main is referenced", result.answer.text)
        else:
            self.assertTrue(result.tools)

    def test_a_level_the_index_does_not_hold_is_said_so(self):
        answer = self.answer("how many actors in Lvl_Nowhere use BP_Lamp?")
        self.assertIn("Lvl_Nowhere is not in the project index.", answer.text)

    def test_an_index_without_references_declines(self):
        graph, router = build()
        try:
            graph.set_meta("asset_dependencies", False)
            self.assertIsNone(answer_lookup(graph, router.lexicon, router.engine.decide("How many actors in the Main level use BP_Lamp?")))
        finally:
            graph.close()


class AnswerPackTests(unittest.TestCase):
    def test_the_answer_says_where_it_comes_from_and_how_old_it_is(self):
        graph, router = build()
        try:
            pack = router.route("How many actors in the Main level use BP_Lamp?", assume_unreal=True).pack
            self.assertTrue(pack.startswith("[unrealcli] source=project-index"))
            self.assertIn("a snapshot built 2026-01-01", pack)
            self.assertIn("The editor is the authority", pack)
            self.assertIn("1 placed actor in Main uses BP_Lamp directly.", pack)
        finally:
            graph.close()

    def test_the_live_check_is_written_out_with_the_depth_asked_for(self):
        graph, router = build(with_own_tools=True)
        try:
            result = router.route("what uses TX_Grain, directly or indirectly?", assume_unreal=True)
            self.assertEqual([tool.node.name for tool in result.tools], ["where_used"])
            self.assertIn(
                'The live check, ready to send: {"toolset_name": "unrealcli.Router", "tool_name": "where_used", "arguments": {"asset": "/Game/Tex/TX_Grain", "depth": 4}}',
                result.pack,
            )
        finally:
            graph.close()


if __name__ == "__main__":
    unittest.main()
