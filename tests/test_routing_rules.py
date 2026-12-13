"""Rules added after the first review: grounding, negation, new names, caps, and the cost model's task definition."""

import time
import unittest
from unittest import mock

from tests import fixtures
from ucli.bench.costmodel import Assumptions, CostModel, SessionState, run_cost_model
from ucli.bench.evalset import EvalItem
from ucli.bench.routing import BM25, BM25_PLUS_GENERIC, FULL, GENERIC_ONLY, evaluate
from ucli.cost import PRICES, Turn, session_cost
from ucli.decision import MAX_ENTITIES, MAX_REQUEST_CHARS, DecisionEngine
from ucli.graph import Graph
from ucli.graph.build import build_from_snapshot
from ucli.lexicon import Lexicon
from ucli.pack import MAX_PROJECT_LINES
from ucli.router import MAX_QUERY_TERMS, Router


def build() -> tuple[Graph, Router]:
    graph = Graph()
    lexicon = fixtures.lexicon()
    build_from_snapshot(graph, fixtures.snapshot(), lexicon)
    return graph, Router(graph, lexicon)


class GroundingTests(unittest.TestCase):
    """Uses the shipped vocabulary: which words tie a prompt to the Unreal editor is its job."""

    @classmethod
    def setUpClass(cls):
        cls.engine = DecisionEngine(Lexicon.load())

    def test_ordinary_developer_prompts_are_not_about_unreal(self):
        for prompt in (
            "git commit the changes",
            "run the tests",
            "fix the error in cli.py",
            "read the file config.ini",
            "rename the variable in signature.py",
            "revert my last change to router.py",
            "write a python script that parses the csv",
            "what changed in the last commit?",
            "delete the temp folder",
        ):
            self.assertFalse(self.engine.decide(prompt).grounded, prompt)

    def test_an_asset_a_situation_or_an_unreal_word_grounds_a_prompt(self):
        for prompt in (
            "set the roughness on MI_Rock to 0.4",  # a name with an asset prefix
            "rename everything under /Game/Props",  # a content path
            "delete the actor I have selected",  # a situation in the editor
            "add a health bar to the HUD",  # an Unreal phrase
            "why is the navmesh not building",  # a single unmistakable word
            "run the automation tests",  # an Unreal phrase, unlike "run the tests"
        ):
            self.assertTrue(self.engine.decide(prompt).grounded, prompt)

    def test_a_vocabulary_that_marks_nothing_grounds_every_term(self):
        self.assertTrue(DecisionEngine(fixtures.lexicon()).decide("tint the paint").grounded)


class DecisionRuleTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, cls.router = build()
        cls.addClassCleanup(cls.graph.close)
        cls.engine = cls.router.engine

    def test_a_request_that_only_says_what_not_to_do_asks_for_nothing(self):
        decision = self.engine.decide("don't delete the paints")
        self.assertTrue(decision.negated)
        self.assertEqual((decision.verb, decision.risk), ("", "low"))
        self.assertEqual(self.router.route("don't delete the paints").pack, "")
        self.assertEqual(self.router.route("never remove PT_Red").pack, "")
        # A question is not a negation just because nothing but its asset is left.
        self.assertFalse(self.engine.decide("what's in 'Main'?").negated)

    def test_a_negated_clause_does_not_come_back_through_the_query(self):
        keep = self.router._query_terms(self.engine.decide("move PT_Red but don't delete it"))
        self.assertIn("mov", keep)
        self.assertNotIn("delet", keep)

    def test_a_new_name_is_not_looked_up_or_grounded(self):
        decision = self.engine.decide("rename PT_Red to PT_Crimson")
        self.assertEqual([(e.text, e.target) for e in decision.entities], [("PT_Red", False), ("PT_Crimson", True)])
        self.assertNotIn("find_assets", decision.operations)
        self.assertNotIn("PT_Crimson", self.router.route("rename PT_Red to PT_Crimson").pack.split("Project assets", 1)[-1].split("\n\n", 1)[0])
        named = self.engine.decide("create a paint called PT_Fresh")
        self.assertTrue(named.entities[0].target)
        # "to X" after an ordinary verb names an existing thing.
        self.assertFalse(self.engine.decide("add a gate node to MC_Missing").entities[0].target)

    def test_quoted_names_survive_apostrophes(self):
        for request in ("open the player's 'Main' and list its props", "what's in 'Main'?", 'open the director\'s "Main" stage'):
            self.assertIn("Main", [entity.text for entity in self.engine.decide(request).entities], request)

    def test_described_assets_with_a_one_letter_prefix_are_found(self):
        snapshot = fixtures.snapshot()
        snapshot["assets"].append({"package": "/Game/Tex/T_GridChecker_A", "name": "T_GridChecker_A", "class": "Swatch", "deps": [], "tags": {}})
        lexicon = Lexicon.load()
        with Graph() as graph:
            build_from_snapshot(graph, snapshot, lexicon)
            decision = DecisionEngine(lexicon, graph).decide("make the grid checker texture brighter")
            self.assertEqual([(e.text, e.exact) for e in decision.entities], [("T_GridChecker_A", False)])

    def test_who_uses_it_versus_what_it_uses(self):
        engine = DecisionEngine(Lexicon.load(), self.graph)
        self.assertEqual(engine.decide("Where does the game use TX_Grain?").operations, ["where_used"])
        self.assertEqual(engine.decide("does anything use TX_Grain?").operations, ["where_used"])
        self.assertEqual(engine.decide("What does BP_Lamp depend on?").operations, ["depends_on"])
        self.assertEqual(engine.decide("what does BP_Lamp use?").operations, ["depends_on"])

    def test_a_pasted_log_is_cut_and_stays_fast(self):
        log = "\n".join(f"LogTemp: Warning: SM_Missing_{index} failed to load where is the mesh" for index in range(4000))
        started = time.perf_counter()
        result = self.router.route("why does this fail? " + log)
        self.assertLess(time.perf_counter() - started, 5.0)
        self.assertLessEqual(len(result.decision.request), MAX_REQUEST_CHARS)
        self.assertLessEqual(len(result.decision.entities), MAX_ENTITIES)
        self.assertLessEqual(len(self.router._query_terms(result.decision)), MAX_QUERY_TERMS)
        asset_lines = result.pack.split("Project assets named in the request", 1)[-1].split("\n\n", 1)[0].count("\n") if "Project assets" in result.pack else 0
        self.assertLessEqual(asset_lines, MAX_PROJECT_LINES)
        self.assertLess(len(result.pack), 12000)

    def test_tools_that_share_no_word_with_the_request_are_a_guess(self):
        result = self.router.route("wobble BP_Lamp sideways")
        self.assertLessEqual(result.retrieval_confidence, 0.3)
        self.assertIn("treated as a guess", " ".join(result.decision.reasons))
        self.assertGreater(self.router.route("place BP_Lamp on the stage").retrieval_confidence, 0.3)


class CostModelTests(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        cls.graph, _router = build()
        cls.addClassCleanup(cls.graph.close)
        tools = [node.key for node in cls.graph.nodes("tool")]
        cls.sizes = {
            "list_toolsets_chars": 3000,
            "toolsets": {node.key: {"describe_chars": 900, "tools": 4} for node in cls.graph.nodes("toolset")},
            "describe_tools_chars": {name: 400 for name in tools},
        }

    def item(self, **fields):
        base = {"id": "x", "text": "set the gloss on PT_Red to 0.8", "expected_route": "tools", "gold_any": ["demo.PaintTools.SetFinish"], "access": "write"}
        base.update(fields)
        return EvalItem.from_dict(base)

    def test_what_a_task_needs(self):
        single = self.item(gold_any=["demo.PaintTools.SetFinish", "demo.PaintTools.SetTone"])
        self.assertTrue(single.satisfied_by({"demo.PaintTools.SetTone"}))  # any accepted first call will do
        multi = self.item(gold_all=["demo.PaintTools.SetFinish", "demo.PaintTools.GetFinish"])
        self.assertFalse(multi.satisfied_by({"demo.PaintTools.SetFinish"}))  # a multi-step task needs all of them
        self.assertTrue(multi.satisfied_by({"demo.PaintTools.SetFinish", "demo.PaintTools.GetFinish"}))
        fallback_only = self.item(gold_any=[], gold_fallback=["demo.LibraryTools.SetProperties"])
        self.assertTrue(fallback_only.satisfied_by({"demo.LibraryTools.SetProperties"}))

    def test_the_stock_oracle_goes_for_the_cheapest_correct_alternative(self):
        sizes = dict(self.sizes, describe_tools_chars=dict(self.sizes["describe_tools_chars"], **{"demo.PaintTools.SetTone": 50}))
        model = CostModel(self.graph, sizes)
        task = model.task_for(self.item(gold_any=["demo.PaintTools.SetFinish", "demo.PaintTools.SetTone"]))
        self.assertEqual(task.targets, ["demo.PaintTools.SetTone"])
        self.assertIsNone(model.task_for(self.item(gold_any=["demo.NoSuch.Tool"])))
        self.assertEqual(model.task_for(self.item(expected_route="none", gold_any=[])).kind, "none")

    def test_a_partial_pack_pays_for_what_is_missing_but_not_for_a_wasted_call(self):
        model = CostModel(self.graph, self.sizes)
        hit = model.plan("router-hook", model.task_for(self.item()), SessionState())
        self.assertFalse(hit.miss)
        self.assertEqual(hit.discovery_chars, [])
        # A tool the router cannot know about: the pack helps with nothing.
        nothing = model.plan("router-hook", model.task_for(self.item(text="zzz qqq PT_Red", gold_any=["demo.GraphTools.CompileMachine"])), SessionState())
        self.assertTrue(nothing.miss)
        self.assertEqual(nothing.discovery_chars[0], model.wasted_call_chars)
        partial = model.plan(
            "router-hook",
            model.task_for(self.item(gold_all=["demo.PaintTools.SetFinish", "demo.GraphTools.CompileMachine"])),
            SessionState(),
        )
        self.assertTrue(partial.miss)
        self.assertNotIn(model.wasted_call_chars, partial.discovery_chars[:1])
        self.assertEqual(partial.discovery_chars, [3000, 900, 400])  # listing, one toolset, one tool: only what was missing

    def test_recovery_follows_the_arm_it_is_compared_with(self):
        model = CostModel(self.graph, self.sizes)
        task = model.task_for(self.item(text="zzz qqq PT_Red", gold_any=["demo.GraphTools.CompileMachine"]))
        through_map = model.plan("router-hook+map", task, SessionState())
        self.assertEqual(through_map.discovery_chars, [model.wasted_call_chars, 400])  # no listing, no toolset: straight to the tool
        scripted = model.plan("router-hook-scripted", task, SessionState())
        self.assertGreaterEqual(sum(scripted.discovery_chars), sum(model.plan("router-hook", task, SessionState()).discovery_chars))

    def test_requests_that_need_no_tool_still_pay_for_what_is_injected(self):
        model = CostModel(self.graph, self.sizes)
        task = model.task_for(self.item(expected_route="none", gold_any=[], text="set the gloss on PT_Red to 0.8"))
        injected = model.plan("router-hook", task, SessionState())
        self.assertGreater(injected.injected_chars, 0)
        self.assertFalse(injected.needs_tool_call)
        self.assertEqual(model.plan("epic-oracle", task, SessionState()).added_chars, 0)

    def test_unaided_choice_can_be_made_fallible_and_errs_on_the_same_tasks_everywhere(self):
        sure = CostModel(self.graph, self.sizes, Assumptions(selection_error=0.0))
        unsure = CostModel(self.graph, self.sizes, Assumptions(selection_error=1.0))
        task = sure.task_for(self.item())
        self.assertEqual(len(unsure.plan("epic-oracle", task, SessionState()).discovery_chars), len(sure.plan("epic-oracle", task, SessionState()).discovery_chars) + 2)
        self.assertEqual(len(unsure.plan("static-map", task, SessionState()).discovery_chars), len(sure.plan("static-map", task, SessionState()).discovery_chars) + 2)
        self.assertEqual(unsure.plan("router-hook", task, SessionState()).discovery_chars, [])  # the pack held it: nothing to choose unaided
        self.assertEqual(unsure.errs(task.item), unsure.errs(task.item))

    def test_sessions_report_every_arm_and_who_was_in_the_pool(self):
        items = [
            self.item(id="a"),
            self.item(id="b", text="connect two nodes in MC_Crane", gold_any=["demo.GraphTools.ConnectNodes"]),
            self.item(id="c", expected_route="none", gold_any=[], text="what is a machine graph?"),
            self.item(id="d", gold_any=["demo.NoSuch.Tool"]),
        ]
        results = run_cost_model(self.graph, items, self.sizes, Assumptions(), [1, 3], sessions_per_size=20)
        self.assertEqual(results["pool"], {"tool_tasks": 2, "multi_step": 0, "no_tool_requests": 1, "skipped_no_scorable_label": ["d"]})
        for arm in ("epic-oracle", "static-map", "router-hook", "router-hook-scripted", "router-hook+map", "oracle-pack"):
            self.assertIn("usd_per_task", results["arms"][arm]["1"])
        self.assertLessEqual(results["arms"]["oracle-pack"]["1"]["usd_per_task"]["claude-opus-5-5"]["cached"], results["arms"]["router-hook"]["1"]["usd_per_task"]["claude-opus-5-5"]["cached"])

    def test_the_hooks_session_cap_is_modeled(self):
        from ucli.hook import SESSION_CHAR_CAP

        model = CostModel(self.graph, self.sizes)
        task = model.task_for(self.item())
        room = SessionState()
        sent = model.plan("router-hook", task, room)
        self.assertGreater(sent.injected_chars, 0)
        self.assertEqual(room.hook_chars, sent.injected_chars)
        # A pack that would take the session past the cap is not sent: the model never sees
        # its tools, and the request is recovered like any other miss.
        full = SessionState(hook_chars=SESSION_CHAR_CAP - 10)
        capped = model.plan("router-hook", task, full)
        self.assertEqual((capped.injected_chars, capped.miss, full.hook_chars), (0, True, SESSION_CHAR_CAP - 10))
        self.assertEqual(full.packed, set())
        self.assertEqual(capped.discovery_chars, [model.wasted_call_chars, 3000, 900, 400])
        # The route tool is called by the model: the hook's cap does not apply to it.
        self.assertFalse(model.plan("router-tool", task, SessionState(hook_chars=SESSION_CHAR_CAP - 10)).miss)
        results = run_cost_model(self.graph, [self.item(id="a")], self.sizes, Assumptions(), [1, 2], sessions_per_size=5)
        self.assertEqual(results["sessions"], {"sampled_per_size": 5, "seed": 7, "hook_session_cap_chars": SESSION_CHAR_CAP})

    def test_long_prompts_move_to_the_higher_price_tier(self):
        haiku = PRICES["claude-haiku-5-5"]
        small = session_cost([Turn(1000, 0)], haiku, static_prefix_tokens=50_000, caching=False).total_cost
        large = session_cost([Turn(1000, 0)], haiku, static_prefix_tokens=150_000, caching=False).total_cost
        self.assertAlmostEqual(small, 51_000 * 0.10 / 1e6)
        self.assertAlmostEqual(large, 151_000 * 0.50 / 1e6)

    def test_a_warm_prefix_is_read_not_written(self):
        opus = PRICES["claude-opus-5-5"]
        cold = session_cost([Turn(100, 0)], opus, static_prefix_tokens=20_000).total_cost
        warm = session_cost([Turn(100, 0)], opus, static_prefix_tokens=20_000, warm_prefix_tokens=20_000).total_cost
        self.assertAlmostEqual(cold, 20_100 * 4.0 * 1.25 / 1e6)
        self.assertAlmostEqual(warm, (20_000 * 4.0 * 0.05 + 100 * 4.0 * 1.25) / 1e6)


class RoutingBenchTests(unittest.TestCase):
    def test_baselines_that_ignore_the_request_are_scored_next_to_the_router(self):
        graph, router = build()
        self.addCleanup(graph.close)
        items = [
            EvalItem.from_dict({"id": "a", "text": "set the gloss on PT_Red to 0.8", "expected_route": "tools", "gold_any": ["demo.PaintTools.SetFinish"], "access": "write"}),
            EvalItem.from_dict({"id": "b", "text": "what uses TX_Grain?", "expected_route": "graph", "gold_any": ["demo.LibraryTools.GetReferencers"], "access": "read"}),
            EvalItem.from_dict({"id": "c", "text": "tint PT_Blue and connect two nodes in MC_Crane", "expected_route": "tools", "gold_any": ["demo.PaintTools.SetTone"],
                                "gold_all": ["demo.PaintTools.SetTone", "demo.GraphTools.ConnectNodes", "demo.NoSuch.Tool"], "access": "write"}),
        ]
        import ucli.bench.routing as routing

        original = routing.Scorer.__init__

        def with_fixture_lexicon(self, graph, lexicon=None):
            original(self, graph, fixtures.lexicon())

        routing.Scorer.__init__ = with_fixture_lexicon
        self.addCleanup(setattr, routing.Scorer, "__init__", original)
        results = evaluate(graph, items, samples=20)
        self.assertEqual(results["invalid_labels"], ["c"])  # a multi-step label with a tool this catalog lacks cannot be scored
        self.assertEqual(results["label_names_missing_from_catalog"]["gold_all"], 1)
        table = results["variants"]
        self.assertEqual(list(table)[:3], [GENERIC_ONLY, BM25, BM25_PLUS_GENERIC])
        # The fixture vocabulary names GetReferencers as a first-step tool, so a pack that
        # ignores the request already "hits" the lookup: the baseline exists to show that.
        self.assertEqual(table[GENERIC_ONLY]["pack_hit"], 0.5)
        self.assertIsNone(table[GENERIC_ONLY]["recall@5"])
        self.assertGreaterEqual(table[BM25_PLUS_GENERIC]["pack_hit"], table[BM25]["pack_hit"])
        self.assertEqual(table[FULL]["pack_hit"], 1.0)
        self.assertIsNone(table["full - verbs"]["pack_hit_ci95"])  # not computed is written as null, not as zeros
        self.assertIn(f"{FULL} vs {BM25_PLUS_GENERIC}", results["comparisons"])
        self.assertIn("anywhere_in_pack", results["acting_tools_on_read_requests"])


class MalformedCatalogTests(unittest.TestCase):
    def test_one_unreadable_tool_does_not_stop_the_index(self):
        snapshot = fixtures.snapshot()
        snapshot["toolsets"].append({
            "name": "odd.PluginTools",
            "description": "Tools from a plugin with unusual schemas.",
            "tools": [
                {"name": "odd.PluginTools.Wobble", "description": "Wobbles a prop.", "inputSchema": {"type": "object", "properties": ["not", "a", "mapping"], "required": "prop"}, "annotations": {"accessMode": "write"}},
                {"name": "odd.PluginTools.Jiggle", "description": "Jiggles a prop.", "inputSchema": "not even an object", "annotations": {"accessMode": "write"}},
            ],
        })
        with Graph() as graph:
            stats = build_from_snapshot(graph, snapshot, fixtures.lexicon())
            self.assertIsNotNone(graph.node("tool", "odd.PluginTools.Wobble"))
            self.assertIsNotNone(graph.node("tool", "demo.PaintTools.SetFinish"))  # the rest of the catalog is intact
            router = Router(graph, fixtures.lexicon())
            pack = router.route("wobble the prop on the stage", assume_unreal=True).pack
            self.assertIn("Wobble", pack)  # still found by its text, and printing it does not raise
            self.assertIsInstance(stats, dict)


class ReportTests(unittest.TestCase):
    def test_generated_blocks_replace_only_what_is_between_their_markers(self):
        from ucli.bench.report import replace_block

        text = "intro\n<!-- RESULTS:BEGIN -->\nold numbers\n<!-- RESULTS:END -->\noutro\n"
        self.assertEqual(replace_block(text, "RESULTS", "new numbers"), "intro\n<!-- RESULTS:BEGIN -->\nnew numbers\n<!-- RESULTS:END -->\noutro\n")
        with self.assertRaises(ValueError):
            replace_block("no markers here", "RESULTS", "x")

    def test_cost_differences_are_phrased_from_the_numbers(self):
        from ucli.bench.report import _delta, _versus

        def row(dollars):
            return {"usd_per_task": {"claude-opus-5-5": {"cached": dollars}}}

        self.assertEqual(_delta(row(0.08), row(0.10)), "20% cheaper")
        self.assertEqual(_versus(row(0.12), row(0.10)), "20% more expensive than")
        self.assertEqual(_versus(row(0.1004), row(0.10)), "about the same price as")

    @staticmethod
    def split(full_hit, base_hit, p_hit, p_complete, n=100):
        """The parts of a routing result the summary reads."""
        return {
            "variants": {
                FULL: {"n": n, "pack_hit": full_hit, "pack_complete": 0.4, "pack_chars_mean": 4000},
                BM25_PLUS_GENERIC: {"n": n, "pack_hit": base_hit, "pack_complete": 0.35, "pack_chars_mean": 8000},
            },
            "comparisons": {f"{FULL} vs {BM25_PLUS_GENERIC}": {"pack_hit": {"mcnemar_p": p_hit}, "pack_complete": {"mcnemar_p": p_complete}}},
        }

    def test_the_summary_says_when_a_lead_on_the_tuned_split_does_not_hold_up(self):
        from ucli.bench.report import _headline

        lost = "is not reproduced on the requests it was not tuned on"
        held_out = ("Held-out test split", self.split(0.64, 0.62, 0.7, 0.8))
        dev = ("Dev split (the rules were tuned on it; shown for comparison)", self.split(0.80, 0.72, 0.08, 0.007))
        text = "\n".join(_headline([held_out, dev]))
        self.assertIn("- Held-out test split (n = 100): a correct first tool is in the router's pack for 64.0% of requests and in the baseline's for 62.0%", text)
        self.assertIn("- Dev split (n = 100)", text)
        self.assertIn("The router's packs are 50% the size of the baseline's.", text)
        self.assertIn(lost, text)
        # A lead that does hold up on held-out requests is not explained away.
        text = "\n".join(_headline([("Held-out test split", self.split(0.80, 0.62, 0.001, 0.2)), dev]))
        self.assertNotIn(lost, text)
        self.assertIn("read its numbers as the optimistic ones", text)
        # Without a tuned split there is nothing to compare with.
        self.assertNotIn("dev split", "\n".join(_headline([held_out])).lower())
        # Nothing is said to be lost without a held-out split that was tested.
        self.assertNotIn(lost, "\n".join(_headline([dev])))
        untested = self.split(0.95, 0.40, None, None)
        self.assertNotIn(lost, "\n".join(_headline([("Held-out test split", untested), dev])))
        self.assertNotIn("McNemar", "\n".join(_headline([("Held-out test split", untested)])))
        # A dev difference in the baseline's favor is not a lead of the router.
        behind = self.split(0.50, 0.72, 0.001, 0.9)
        behind["variants"][FULL]["pack_complete"] = 0.30
        self.assertNotIn(lost, "\n".join(_headline([held_out, ("Dev split (the rules were tuned on it; shown for comparison)", behind)])))
        # "The smaller pack" is claimed only where the packs are smaller, and no size is printed without one.
        bigger = self.split(0.64, 0.62, 0.7, 0.8)
        bigger["variants"][FULL]["pack_chars_mean"] = 9000
        text = "\n".join(_headline([("Held-out test split", bigger), dev]))
        self.assertIn(lost, text)
        self.assertNotIn("What holds up is the smaller pack", text)
        empty = self.split(0.64, 0.62, 0.7, 0.8)
        empty["variants"][BM25_PLUS_GENERIC]["pack_chars_mean"] = 0
        self.assertNotIn("the size of the baseline's", "\n".join(_headline([("Held-out test split", empty)])))

    def test_the_graph_check_reports_what_differs_by_design_apart(self):
        from ucli.bench.report import _graph_check_section

        check = {
            "assets_checked": 252, "calls_that_failed": 0, "scope": "one-hop edges between packages under /Game/", "graph_built": "then", "measured_at": "now",
            "referencers": {"assets_exact": 252, "live_edges": 613, "missing_in_graph": 0, "extra_in_graph": 0},
            "dependencies": {"assets_exact": 251, "live_edges": 526, "missing_in_graph": 2, "extra_in_graph": 0},
            "level_own_placed_actors_left_out": 67,
            "stale_references": {"edges": 16, "targets": 10, "listed_by_the_live_tool": 0, "checked_with_exists": True, "confirmed_absent": 10, "found_to_exist": 0},
        }
        text = "\n".join(_graph_check_section(check))
        self.assertIn("| What an asset depends on | 251 of 252 | 526 | 2 | 0 |", text)
        self.assertIn("67 of the live referencers are a level's own placed actors", text)
        self.assertIn("16 references to 10 packages", text)
        self.assertIn("confirmed 10 of the 10 as absent", text)
        check["stale_references"]["checked_with_exists"] = False
        self.assertIn("could not be confirmed", "\n".join(_graph_check_section(check)))
        # When the engine contradicts a stale label, the page says so instead of "leaves these out".
        check["stale_references"].update(checked_with_exists=True, listed_by_the_live_tool=1, found_to_exist=1, confirmed_absent=9)
        text = "\n".join(_graph_check_section(check))
        self.assertIn("**Disagreement.**", text)
        self.assertIn("lists 1 of", text)
        self.assertNotIn("leaves these out", text)

    @staticmethod
    def cost(miss_once=0.652, miss_session=0.634):
        """The parts of a cost result the README block and the cost section read."""

        def row(dollars, miss):
            usd = {model: {"cached": dollars, "uncached": dollars * 5} for model in ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")}
            return {"usd_per_task": usd, "miss_rate": miss, "added_chars_per_task": 1000, "added_tokens_per_task_est": 400, "discovery_turns_per_task": 1.5}

        from ucli.bench.costmodel import ARMS

        return {
            "arms": {arm: {"1": row(0.2, miss_once), "5": row(0.1, miss_session)} for arm in ARMS},
            "pool": {"tool_tasks": 138, "multi_step": 74, "no_tool_requests": 12, "skipped_no_scorable_label": []},
            "sessions": {"sampled_per_size": 300, "seed": 7, "hook_session_cap_chars": 60000},
            "meta": {
                "eval_file": "test.jsonl", "eval_hash": "abc", "split": "test",
                "assumptions": {"chars_per_token": 2.5, "prefix_tokens": 20000, "output_tokens_per_turn": 150, "result_tokens": 150, "scripted_batch": 2, "scripted_rounds": 3, "warm_prefix": False, "selection_error": 0.0},
            },
        }

    def test_the_readme_gives_the_share_of_requests_and_says_what_a_session_figure_is(self):
        from ucli.bench.report import readme_results_block

        text = readme_results_block(None, None, None, self.cost(), None)
        # 65.2% of the 138 requests; the 63.4% belongs to sampled sessions, where earlier requests help.
        self.assertIn("all 138 requests of the test split that need a tool", text)
        self.assertIn("For 65.2% of them the router's pack lacked something the task needed", text)
        self.assertIn("averages over 300 random sessions of 5 requests", text)
        self.assertIn("there 63.4% of requests still needed discovery", text)
        fresh = self.cost()
        fresh["meta"]["split"] = "fresh"
        self.assertIn("of the fresh split", readme_results_block(None, None, None, fresh, None))

    def test_the_cost_section_says_how_sessions_are_drawn_and_what_the_miss_column_counts(self):
        from ucli.bench.report import _cost_section

        text = "\n".join(_cost_section(self.cost(), 0))
        self.assertIn("### Run 1 (test.jsonl)", text)
        self.assertIn("Longer sessions are 300 random draws from the pool (seed 7)", text)
        self.assertIn("The hook adds at most 60,000 characters to one session", text)
        self.assertIn("| Arm | Characters added | Tokens (est.) | Discovery turns | Pack lacks something |", text)
        self.assertIn("| Arm | Characters added | Tokens (est.) | Discovery turns | Still lacks something |", text)

    def test_the_published_page_is_what_the_documented_command_writes(self):
        # "ucli bench report --out docs/benchmarks.md --readme README.md --figures docs/figures
        # --name-held-out-tasks", as CLAUDE.md gives it, must reproduce the committed page, the
        # README's generated blocks and the figures from evals/results.
        import contextlib
        import io
        import os
        import shutil
        import tempfile

        from ucli import cli

        root = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
        if not os.path.isfile(os.path.join(root, "docs", "benchmarks.md")):
            self.skipTest("the benchmark page has not been generated in this checkout")
        scratch = tempfile.mkdtemp(prefix="ucli_report_")
        self.addCleanup(shutil.rmtree, scratch, ignore_errors=True)
        readme = shutil.copy(os.path.join(root, "README.md"), os.path.join(scratch, "README.md"))
        # The same layout as the repository, so the page links to its figures the same way.
        os.makedirs(os.path.join(scratch, "docs"))
        page = os.path.join(scratch, "docs", "benchmarks.md")
        figures = os.path.join(scratch, "docs", "figures")
        previous = os.getcwd()
        os.chdir(root)
        try:
            with contextlib.redirect_stdout(io.StringIO()):
                self.assertEqual(cli.main(["bench", "report", "--out", page, "--readme", readme, "--figures", figures, "--name-held-out-tasks"]), 0)
        finally:
            os.chdir(previous)

        def text(path):
            with open(path, encoding="utf-8") as handle:
                return handle.read().replace("\r\n", "\n")

        written = text(page)
        self.assertIn("### Modeled discovery cost", written)  # the cost runs are read without being named
        self.assertEqual(written, text(os.path.join(root, "docs", "benchmarks.md")), "docs/benchmarks.md is out of date: regenerate it")
        self.assertEqual(text(readme), text(os.path.join(root, "README.md")), "the README's generated blocks are out of date: regenerate them")
        for name in sorted(os.listdir(figures)):
            published = os.path.join(root, "docs", "figures", name)
            self.assertTrue(os.path.isfile(published), f"docs/figures/{name} is missing: regenerate the figures")
            self.assertEqual(text(os.path.join(figures, name)), text(published), f"docs/figures/{name} is out of date: regenerate it")


class VerifyTests(unittest.TestCase):
    def test_live_replies_are_reduced_to_project_packages(self):
        from ucli.bench.verify import _packages, _return_value

        structured = {"structuredContent": {"returnValue": ["/Game/A/B.B", "/Engine/Basic/Cube", "/Game/C"]}}
        self.assertEqual(_packages(_return_value(structured)), {"/Game/A/B", "/Game/C"})
        as_text = {"content": [{"type": "text", "text": '{"returnValue": ["/Game/X"]}'}]}
        self.assertEqual(_packages(_return_value(as_text)), {"/Game/X"})
        self.assertIsNone(_packages(_return_value({"content": [{"type": "text", "text": "not json"}]})))

    def test_differences_that_are_by_design_are_not_counted_as_errors(self):
        from tests import fixtures
        from ucli.bench.verify import compare
        from ucli.graph import Graph
        from ucli.graph.build import build_from_snapshot

        snapshot = fixtures.snapshot()
        snapshot["assets"].append({"package": "/Game/Paints/PT_Faded", "name": "PT_Faded", "class": "Paint", "deps": ["/Game/Tex/TX_Grain", "/Game/Tex/TX_Gone"], "tags": {}})
        graph = Graph()
        self.addCleanup(graph.close)
        build_from_snapshot(graph, snapshot, fixtures.lexicon())
        actors = {"/Game/__ExternalActors__/Stages/Main/0/AB/LAMP1", "/Game/__ExternalActors__/Stages/Main/0/CD/LAMP2"}

        # The engine lists a level's own actors as its referencers; lookups leave them out.
        level = compare(graph, graph.node("asset", "/Game/Stages/Main"), set(actors), {"/Game/Props/BP_Lamp", *actors})
        self.assertEqual((level["referencers"]["missing"], level["referencers"]["extra"], level["own_actors"]), (set(), set(), actors))
        self.assertEqual((level["dependencies"]["missing"], level["dependencies"]["extra"]), (set(), set()))

        # The engine leaves out a dependency whose target is gone; the graph keeps it apart.
        faded = compare(graph, graph.node("asset", "/Game/Paints/PT_Faded"), set(), {"/Game/Tex/TX_Grain"})
        self.assertEqual((faded["dependencies"]["missing"], faded["dependencies"]["extra"], faded["stale"]), (set(), set(), {"/Game/Tex/TX_Gone"}))
        self.assertEqual(faded["stale_listed_live"], set())

        # Real disagreements still show, both ways.
        grain = compare(graph, graph.node("asset", "/Game/Tex/TX_Grain"), {"/Game/Paints/PT_Red", "/Game/Paints/PT_New"}, set())
        self.assertEqual(grain["referencers"]["missing"], {"/Game/Paints/PT_New"})
        self.assertEqual(grain["referencers"]["extra"], {"/Game/Paints/PT_Blue", "/Game/Paints/PT_Faded"})
        # A target the graph calls stale but the engine lists is reported, not hidden.
        self.assertEqual(compare(graph, graph.node("asset", "/Game/Paints/PT_Faded"), set(), {"/Game/Tex/TX_Gone"})["stale_listed_live"], {"/Game/Tex/TX_Gone"})

    def test_graph_refs_notes_references_to_a_moved_assets_old_path(self):
        import contextlib
        import io
        from types import SimpleNamespace

        from tests import fixtures
        from ucli import cli
        from ucli.graph import Graph
        from ucli.graph.build import build_from_snapshot

        snapshot = fixtures.snapshot()
        snapshot["assets"] += [
            {"package": "/Game/Solo/PT_Solo", "name": "PT_Solo", "class": "Paint", "deps": [], "tags": {}},
            {"package": "/Game/Paints/PT_Moves", "name": "PT_Moves", "class": "Paint", "deps": ["/Game/Old/PT_Solo"], "tags": {}},
        ]
        graph = Graph()
        self.addCleanup(graph.close)
        build_from_snapshot(graph, snapshot, fixtures.lexicon())
        out = io.StringIO()
        with contextlib.redirect_stdout(out):
            cli._graph_query(graph, SimpleNamespace(what="refs", name="PT_Solo", depth=1))
        lines = out.getvalue().splitlines()
        self.assertEqual(lines[0], "/Game/Solo/PT_Solo (Paint): 0 referencers within 1 hop(s)")
        self.assertEqual(lines[1], "also under this name: nothing is saved at /Game/Old/PT_Solo, which 1 package(s) still reference")
        self.assertIn("/Game/Paints/PT_Moves", lines[2])

    def check_against(self, exists, lists_stale):
        """verify_references against a stand-in editor whose registry is the fixture project plus PT_Faded."""
        import json
        from unittest import mock

        from tests import fake_mcp, fixtures
        from ucli.bench import verify
        from ucli.graph import Graph
        from ucli.graph.build import build_from_snapshot

        snapshot = fixtures.snapshot()
        snapshot["assets"].append({"package": "/Game/Paints/PT_Faded", "name": "PT_Faded", "class": "Paint", "deps": ["/Game/Tex/TX_Grain", "/Game/Tex/TX_Gone"], "tags": {}})
        rows = {row["package"]: row["deps"] for row in snapshot["assets"]}

        class Editor(fake_mcp.FakeUnreal):
            def call(self, name, arguments):
                if name == "call_tool" and arguments.get("toolset_name") == verify.ASSET_TOOLSET:
                    tool, given = arguments["tool_name"], arguments.get("arguments") or {}
                    if tool == "GetDependencies":
                        # Like the engine's tool: object paths of assets, so a target that is gone is left out.
                        value = [f"{dep}.{dep.rsplit('/', 1)[-1]}" for dep in rows.get(given["assetPath"], []) if dep in rows or lists_stale]
                    elif tool == "GetReferencers":
                        value = [package for package, deps in rows.items() if given["assetPath"] in deps]
                    else:
                        value = given["path"] in rows or exists
                    payload = {"returnValue": value}
                    return {"content": [{"type": "text", "text": json.dumps(payload)}], "structuredContent": payload}
                return super().call(name, arguments)

        graph = Graph()
        self.addCleanup(graph.close)
        build_from_snapshot(graph, snapshot, fixtures.lexicon())
        editor = Editor()
        self.addCleanup(editor.close)
        with mock.patch.object(verify, "wait_for_tools", lambda url: 1):
            return verify.verify_references(editor.url, graph)

    def test_a_graph_that_agrees_with_the_editor_checks_clean(self):
        result = self.check_against(exists=False, lists_stale=False)
        checked = result["assets_checked"]
        self.assertEqual((result["referencers"]["assets_exact"], result["dependencies"]["assets_exact"], result["calls_that_failed"]), (checked, checked, 0))
        self.assertEqual(result["level_own_placed_actors_left_out"], 2)
        self.assertEqual(result["stale_references"], {"edges": 1, "targets": 1, "listed_by_the_live_tool": 0, "checked_with_exists": True, "confirmed_absent": 1, "found_to_exist": 0})

    def test_a_stale_label_the_editor_contradicts_is_a_mismatch(self):
        import contextlib
        import io
        from unittest import mock

        from ucli.bench import cli as bench_cli

        result = self.check_against(exists=True, lists_stale=True)
        checked = result["assets_checked"]
        self.assertEqual(result["dependencies"]["assets_exact"], checked - 1)  # PT_Faded holds a label the engine contradicts
        self.assertEqual(result["dependencies"]["examples"], [{"asset": "/Game/Paints/PT_Faded", "missing_in_graph": 0, "extra_in_graph": 0, "stale_labels_contradicted": 1}])
        self.assertEqual((result["stale_references"]["listed_by_the_live_tool"], result["stale_references"]["found_to_exist"], result["stale_references"]["confirmed_absent"]), (1, 1, 0))
        out = io.StringIO()
        graph = mock.MagicMock()
        with mock.patch("ucli.bench.verify.verify_references", return_value=result), mock.patch("ucli.graph.store.Graph", return_value=graph), \
                mock.patch("ucli.paths.existing_db_path", return_value="unused.db"), contextlib.redirect_stdout(out):
            bench_cli._verify(mock.Mock(mcp="http://127.0.0.1:1/mcp", db="unused.db", limit=0, out=None))
        self.assertIn("DISAGREEMENT: the engine lists 1 of those references among dependencies and finds 1 of the packages", out.getvalue())

    def test_a_stale_target_the_editor_finds_is_a_mismatch_even_if_it_is_not_listed(self):
        from ucli.bench.report import _graph_check_section

        # The dependency tool leaves the target out, but the Exists tool finds it: the label is wrong.
        result = self.check_against(exists=True, lists_stale=False)
        checked = result["assets_checked"]
        self.assertEqual(result["dependencies"]["assets_exact"], checked - 1)
        self.assertEqual(result["dependencies"]["examples"], [{"asset": "/Game/Paints/PT_Faded", "missing_in_graph": 0, "extra_in_graph": 0, "stale_labels_contradicted": 1}])
        self.assertEqual((result["stale_references"]["listed_by_the_live_tool"], result["stale_references"]["found_to_exist"]), (0, 1))
        text = "\n".join(_graph_check_section(result))
        self.assertIn(f"| What an asset depends on | {checked - 1} of {checked} |", text)
        self.assertIn("**Disagreement.** The graph marks 1 reference to 1 package as stale", text)

    def test_commands_that_read_a_graph_say_where_they_looked(self):
        import os
        import tempfile

        from ucli import cli

        # No graph and none named: a message, not a database traceback.
        with tempfile.TemporaryDirectory(prefix="ucli_nodb_") as empty, mock.patch.dict(os.environ):
            os.environ.pop("UCLI_DB", None)
            previous = os.getcwd()
            os.chdir(empty)
            try:
                for argv in (["bench", "catalog"], ["bench", "routing", "--eval", "none.jsonl"], ["bench", "cost", "--eval", "none.jsonl"], ["route", "anything"]):
                    with self.subTest(argv=argv), self.assertRaises(SystemExit) as raised:
                        cli.main(argv)
                    self.assertIn("no knowledge graph at", str(raised.exception))
                    self.assertIn("--db or UCLI_DB", str(raised.exception))
            finally:
                os.chdir(previous)


if __name__ == "__main__":
    unittest.main()
