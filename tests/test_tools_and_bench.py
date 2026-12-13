import contextlib
import io
import json
import os
import shutil
import tempfile
import unittest

from tests import fixtures
from tests.fake_mcp import FakeUnreal
from ucli import cli, hook, snapshot
from ucli.bench.capture import capture_payload_sizes
from ucli.cost import MIN_CACHEABLE_TOKENS, ModelPrice, Turn, price_for, session_cost
from ucli.graph.build import build_database
from ucli.lexicon import Lexicon
from ucli.mcp.client import McpClient, McpError, UnrealMcp, wait_for_tools
from ucli.tokens import RatioCounter, StructuralCounter, make_counter


def run_cli(*argv: str) -> str:
    out = io.StringIO()
    with contextlib.redirect_stdout(out), contextlib.redirect_stderr(io.StringIO()):
        code = cli.main(list(argv))
    assert code == 0, f"ucli {' '.join(argv)} exited {code}"
    return out.getvalue()


class TempDirCase(unittest.TestCase):
    def setUp(self):
        self.dir = tempfile.mkdtemp(prefix="ucli_test_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)

    def path(self, name: str) -> str:
        return os.path.join(self.dir, name)

    def build_db(self) -> str:
        db = self.path("graph.db")
        build_database(fixtures.snapshot(), db)
        return db


class CostTests(unittest.TestCase):
    PRICE = ModelPrice("test", input_per_mtok=10.0, output_per_mtok=50.0, cache_read_multiplier=0.1, cache_write_multiplier=1.25)

    def test_uncached_session_pays_for_the_whole_prompt_every_turn(self):
        turns = [Turn(1000, 100), Turn(2000, 100)]
        result = session_cost(turns, self.PRICE, static_prefix_tokens=5000, caching=False)
        # request 1: 6000 in; request 2: 6000 + 100 (earlier output) + 2000 = 8100 in
        self.assertAlmostEqual(result.input_cost, (6000 + 8100) * 10 / 1e6)
        self.assertAlmostEqual(result.output_cost, 200 * 50 / 1e6)
        self.assertEqual(result.requests, 2)

    def test_cached_session_reads_the_old_prefix_and_writes_only_new_text(self):
        turns = [Turn(1000, 100), Turn(2000, 100)]
        result = session_cost(turns, self.PRICE, static_prefix_tokens=5000, caching=True)
        first = 6000 * 1.25  # nothing cached yet: all of it is written
        second = 6000 * 0.1 + 2100 * 1.25  # the first prompt is read back, the rest is new
        self.assertAlmostEqual(result.input_cost, (first + second) * 10 / 1e6)

    def test_short_prompts_are_not_cached(self):
        tiny = [Turn(100, 10), Turn(100, 10)]
        self.assertLess(100 + 100 + 10, MIN_CACHEABLE_TOKENS)
        cached = session_cost(tiny, self.PRICE, caching=True)
        uncached = session_cost(tiny, self.PRICE, caching=False)
        self.assertAlmostEqual(cached.total_cost, uncached.total_cost)

    def test_price_table_and_counters(self):
        self.assertEqual(price_for("large").model, "claude-opus-5-5")
        self.assertEqual(price_for("claude-haiku-5-5").input_per_mtok, 0.10)
        with self.assertRaises(KeyError):
            price_for("no-such-model")
        self.assertEqual(RatioCounter().count("x" * 250), 100)
        self.assertGreater(StructuralCounter().count('{"a":{"b":[1,2,3]}}'), 5)
        with self.assertRaises(ValueError):
            make_counter("bogus")


class McpTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.server = FakeUnreal()
        self.addCleanup(self.server.close)

    def test_client_speaks_json_and_event_streams(self):
        with McpClient(self.server.url) as client:
            self.assertEqual(client.server_info["name"], "unreal-mcp")
            self.assertEqual(client.instructions, "be kind")
            self.assertEqual(len(client.list_tools()), 4)
            unreal = UnrealMcp(client)
            self.assertIn("- demo.PaintTools: Creates and edits paint assets", unreal.list_toolsets_text())
            reply = unreal.call("demo.PaintTools", "GetFinish", {"name": "Gloss"})
            self.assertEqual(reply["structuredContent"]["returnValue"]["echo"]["tool_name"], "GetFinish")
            with self.assertRaises(McpError):
                client.call_text("call_tool", {"toolset_name": "nope", "tool_name": "x"})

    def test_unreachable_server_raises(self):
        with self.assertRaises(McpError):
            McpClient("http://127.0.0.1:9/mcp", timeout=2).initialize()

    def test_wait_for_tools_outlasts_a_busy_editor(self):
        busy = FakeUnreal(busy_calls=2)
        self.addCleanup(busy.close)
        self.assertEqual(wait_for_tools(busy.url, seconds=30), 7)  # 5 toolsets + 2 bullet lines in a description
        self.assertGreaterEqual(len(busy.calls), 4)

    def test_snapshot_from_mcp_ignores_bullets_in_descriptions(self):
        data = snapshot.from_mcp(self.server.url)
        self.assertEqual(sorted(entry["name"] for entry in data["toolsets"]), sorted(self.server.toolsets))
        self.assertEqual(data["skills"], fixtures.SKILLS)
        self.assertEqual(data["assets"], [])
        stats = build_database(data, self.path("from_mcp.db"))
        self.assertEqual(stats["catalog"]["tools"], 19)

    def test_capture_records_sizes_only(self):
        sizes = capture_payload_sizes(self.server.url)
        self.assertEqual(sizes["list_toolsets_chars"], len(self.server.listing()))
        self.assertEqual(set(sizes["toolsets"]), set(self.server.toolsets))
        self.assertEqual(len(sizes["describe_tools_chars"]), 19)
        self.assertNotIn("Creates and edits", json.dumps(sizes))  # no catalog text, only numbers and names


class HookTests(TempDirCase):
    def setUp(self):
        super().setUp()
        self.db = self.build_db()
        os.environ["UCLI_DB"] = self.db
        self.addCleanup(os.environ.pop, "UCLI_DB", None)
        self.addCleanup(os.environ.pop, "UCLI_HOOK", None)
        state = hook._state_path("test-session")
        if os.path.exists(state):
            os.remove(state)
        self.addCleanup(lambda: os.path.exists(state) and os.remove(state))

    def event(self, prompt: str) -> str:
        out = io.StringIO()
        code = hook.run_hook(io.StringIO(json.dumps({"hook_event_name": "UserPromptSubmit", "prompt": prompt, "cwd": self.dir, "session_id": "test-session"})), out)
        self.assertEqual(code, 0)
        return out.getvalue()

    def test_adds_context_as_hook_json(self):
        payload = json.loads(self.event("set the gloss on PT_Red to 0.8"))
        text = payload["hookSpecificOutput"]["additionalContext"]
        self.assertEqual(payload["hookSpecificOutput"]["hookEventName"], "UserPromptSubmit")
        self.assertIn("PT_Red = /Game/Paints/PT_Red.PT_Red", text)
        self.assertLessEqual(len(text), 9000)

    def test_does_not_repeat_itself_in_a_session(self):
        self.assertTrue(self.event("set the gloss on PT_Red to 0.8"))
        self.assertEqual(self.event("set the gloss on PT_Red to 0.8"), "")

    def test_lookups_are_answered_into_context(self):
        text = json.loads(self.event("what uses TX_Grain?"))["hookSpecificOutput"]["additionalContext"]
        self.assertIn("referenced by 2 assets", text)
        self.assertIn("snapshot", text)

    def test_stays_silent_when_it_should(self):
        for prompt in ("/help", "", "thanks, that looks good", "what is the capital of France?", "zxqv plorb"):
            self.assertEqual(self.event(prompt), "", prompt)
        os.environ["UCLI_HOOK"] = "off"
        self.assertEqual(self.event("set the gloss on PT_Red to 0.8"), "")

    def test_bad_input_and_missing_index_are_silent(self):
        out = io.StringIO()
        self.assertEqual(hook.run_hook(io.StringIO("not json"), out), 0)
        self.assertEqual(out.getvalue(), "")
        os.environ["UCLI_DB"] = self.path("missing.db")
        self.assertEqual(self.event("set the gloss on PT_Red to 0.8"), "")


class CliTests(TempDirCase):
    def test_index_route_graph_map_and_bench(self):
        snapshot_path = self.path("snapshot.json")
        with open(snapshot_path, "w", encoding="utf-8") as handle:
            json.dump(fixtures.snapshot(), handle)
        db = self.path("graph.db")
        self.assertIn("5 toolsets, 19 tools (1 clone), 10 assets, 2 level actors, 1 skill", run_cli("index", "--snapshot", snapshot_path, "--db", db))

        routed = json.loads(run_cli("route", "--db", db, "--json", "set the gloss on PT_Red to 0.8"))
        self.assertEqual(routed["decision"]["entities"][0]["resolved"], ["/Game/Paints/PT_Red"])
        self.assertEqual(routed["tools"][0]["name"].rsplit(".", 2)[-2], "PaintTools")
        self.assertIn("demo.PaintTools", routed["pack"])
        self.assertIn("# intent=", run_cli("route", "--db", db, "--explain", "connect two nodes in MC_Crane"))

        self.assertIn("3  /Game/Props/BP_TallLamp", run_cli("graph", "refs", "TX_Grain", "--depth", "3", "--db", db))
        self.assertIn("/Game/Tex/TX_Grain", run_cli("graph", "deps", "PT_Red", "--db", db))
        self.assertIn("demo.PaintTools.SetTone", run_cli("graph", "tools", "PT_Lacquer", "--db", db))
        self.assertIn('"toolset": 5', run_cli("graph", "stats", "--db", db))
        tool_map = run_cli("map", "--db", db)
        self.assertIn("demo.GraphTools: AddNode, CompileMachine, ConnectNodes, DisconnectNodes, FindNodes", tool_map)
        self.assertNotIn("Joins the output slot", tool_map)  # names only
        run_cli("trim", "--db", db)

        excluded = self.path("excluded.db")
        self.assertIn("4 toolsets", run_cli("index", "--snapshot", snapshot_path, "--db", excluded, "--exclude", "demo.Stage"))

        cards = self.path("cards")
        run_cli("cards", "--db", db, "--out", cards)
        self.assertTrue(os.path.isfile(os.path.join(cards, "index.txt")))

        eval_path = self.path("eval.jsonl")
        items = [
            {"id": "t1", "text": "make PT_Red shinier", "slice": "single", "split": "dev", "expected_route": "tools", "gold_any": ["demo.PaintTools.SetFinish"], "access": "write", "asset_reference": "exact_name"},
            {"id": "t2", "text": "wire two nodes together in MC_Crane", "slice": "single", "split": "dev", "expected_route": "tools", "gold_any": ["demo.GraphSubsystem.ConnectNodes"], "access": "write", "exposed": True},
            {"id": "t3", "text": "put a new gate in MC_Crane, connect it and compile", "slice": "multi", "split": "dev", "expected_route": "tools", "gold_any": ["demo.GraphTools.AddNode"], "gold_all": ["demo.GraphTools.AddNode", "demo.GraphTools.ConnectNodes", "demo.GraphTools.CompileMachine"], "access": "write"},
            {"id": "t4", "text": "what uses TX_Grain?", "slice": "lookup", "split": "dev", "expected_route": "graph", "gold_any": ["demo.LibraryTools.GetReferencers"], "access": "read"},
            {"id": "t5", "text": "what is a machine graph?", "slice": "conceptual", "split": "dev", "expected_route": "none", "gold_any": [], "access": "none"},
            {"id": "t6", "text": "list the props on the stage", "slice": "inspect", "split": "test", "expected_route": "tools", "gold_any": ["demo.StageTools.ListProps"], "access": "read"},
            {"id": "t7", "text": "polish the brass", "slice": "single", "split": "dev", "expected_route": "tools", "gold_any": ["demo.NoSuch.Tool"], "access": "write"},
        ]
        with open(eval_path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(item) for item in items) + "\n")

        results_path = self.path("routing.json")
        printed = run_cli("bench", "routing", "--eval", eval_path, "--db", db, "--split", "dev", "--bootstrap", "50", "--out", results_path, "--failures", "3")
        self.assertIn("full (+ verbs, companions)", printed)
        with open(results_path, encoding="utf-8") as handle:
            results = json.load(handle)
        self.assertEqual(results["invalid_labels"], ["t7"])
        self.assertEqual(results["variants"]["bm25 (text only)"]["n"], 4)
        self.assertEqual(results["routes"]["none"]["silent"], 1.0)
        self.assertEqual(results["routes"]["graph"]["answered_from_graph"], 1.0)
        # Every variant is scored on the pack it would hand over, and an item whose text
        # was seen during tuning is also left out of a second tally.
        self.assertIn("pack_hit", results["variants"]["bm25 (text only)"])
        self.assertEqual(results["without_exposed_items"]["exposed_scored_items"], 1)
        self.assertEqual(results["without_exposed_items"]["full (+ verbs, companions)"]["n"], 3)
        self.assertIn("note", results["meta"])
        self.assertIn("only listed for the dev split", run_cli("bench", "routing", "--eval", eval_path, "--db", db, "--split", "test", "--bootstrap", "0", "--failures", "3"))

        server = FakeUnreal()
        self.addCleanup(server.close)
        sizes_path = self.path("sizes.json")
        run_cli("bench", "capture", "--mcp", server.url, "--out", sizes_path)
        cost_path = self.path("cost.json")
        printed = run_cli("bench", "cost", "--eval", eval_path, "--db", db, "--capture", sizes_path, "--split", "dev", "--sessions", "1,3", "--out", cost_path)
        self.assertIn("router-hook", printed)
        with open(cost_path, encoding="utf-8") as handle:
            cost = json.load(handle)
        oracle = cost["arms"]["epic-oracle"]["1"]
        router = cost["arms"]["router-hook"]["1"]
        self.assertGreater(oracle["discovery_turns_per_task"], router["discovery_turns_per_task"])
        self.assertGreaterEqual(cost["arms"]["epic-scripted"]["1"]["added_chars_per_task"], oracle["added_chars_per_task"])
        self.assertIn("Modeled, not measured", cost["meta"]["note"])
        catalog_path = self.path("catalog.json")
        self.assertIn("eager_definitions_chars", run_cli("bench", "catalog", "--db", db, "--capture", sizes_path, "--out", catalog_path))

        with open(catalog_path, encoding="utf-8") as handle:
            self.assertEqual(
                json.load(handle)["signature_round_trip"],
                {"tools": 19, "schema_tree_mismatches": 0, "signature_text_mismatches": 0, "parameters_printed_as_exact_json": 0},
            )

        page_path = self.path("benchmarks.md")
        printed = run_cli("bench", "report", "--catalog", catalog_path, "--routing-dev", results_path, "--routing-test", self.path("absent.json"), "--cost", cost_path, "--agreement", "", "--out", page_path)
        self.assertIn("skipped:", printed)  # a missing result file is named, not silently dropped
        with open(page_path, encoding="utf-8") as handle:
            page = handle.read()
        self.assertIn("No language model was called", page)
        self.assertIn("all 19 tools were printed and read back", page)
        self.assertIn("| **router-hook** |", page)
        self.assertIn("Dev split", page)
        self.assertNotIn("Held-out test split", page)


class LegacyCoverageTests(TempDirCase):
    REGISTRY = {
        "paint.set_finish": {"params": {"paint": {"type": "FString"}, "name": {"type": "FString"}, "value": {"type": "float"}}},
        "paint.bake_palette": {"params": {}},
        "stage.list_props": {"params": {}},
    }

    def setUp(self):
        super().setUp()
        self.db = self.build_db()
        self.registry = self.path("registry.json")
        with open(self.registry, "w", encoding="utf-8") as handle:
            json.dump(self.REGISTRY, handle)

    def write_reviewed(self, rows):
        path = self.path("reviewed.json")
        with open(path, "w", encoding="utf-8") as handle:
            json.dump({"method": "Reviewed by hand for this test.", "gaps": ["Nothing bakes palettes."], "rows": rows}, handle)
        return path

    def test_automatic_match_finds_a_tool_of_the_same_name(self):
        rows_path = self.path("rows.json")
        self.assertIn("3 legacy commands", run_cli("legacy-coverage", "--registry", self.registry, "--db", self.db, "--json", rows_path))
        with open(rows_path, encoding="utf-8") as handle:
            rows = {row["command"]: row for row in json.load(handle)}
        self.assertEqual(rows["paint.set_finish"]["status"], "same name")
        self.assertEqual(rows["paint.set_finish"]["tool"], "demo.PaintTools.SetFinish")
        self.assertEqual(rows["paint.bake_palette"]["status"], "none found")

    def test_reviewed_table_is_checked_then_rendered(self):
        rows = [
            {"command": "paint.set_finish", "status": "covered", "engine_tool": "demo.PaintTools.SetFinish"},
            {"command": "paint.bake_palette", "status": "unique", "engine_tool": ""},
            {"command": "stage.list_props", "status": "partial", "engine_tool": "demo.StageTools.ListProps", "note": "lists every prop | no filter"},
        ]
        page_path = self.path("coverage.md")
        printed = run_cli("legacy-coverage", "--registry", self.registry, "--db", self.db, "--reviewed", self.write_reviewed(rows), "--out", page_path)
        self.assertIn("1 covered, 1 partial, 1 unique", printed)
        with open(page_path, encoding="utf-8") as handle:
            page = handle.read()
        self.assertIn("| paint | 2 | 1 | 0 | 1 |", page)
        self.assertIn("| `stage.list_props` | partial | `demo.StageTools.ListProps` | lists every prop / no filter |", page)
        self.assertIn("- Nothing bakes palettes.", page)

    def test_reviewed_table_with_invented_tools_or_gaps_is_refused(self):
        rows = [
            {"command": "paint.set_finish", "status": "covered", "engine_tool": "demo.PaintTools.NoSuchTool"},
            {"command": "stage.list_props", "status": "covered", "engine_tool": ""},
            {"command": "stage.fly", "status": "maybe", "engine_tool": ""},
        ]
        out = io.StringIO()
        page_path = self.path("coverage.md")
        with contextlib.redirect_stdout(out):
            code = cli.main(["legacy-coverage", "--registry", self.registry, "--db", self.db, "--reviewed", self.write_reviewed(rows), "--out", page_path])
        self.assertEqual(code, 1)
        printed = out.getvalue()
        for problem in ("unknown_tools: 1", "missing_commands: 1", "unknown_commands: 1", "bad_status: 1", "status_without_tool: 1"):
            self.assertIn(problem, printed)
        self.assertFalse(os.path.exists(page_path))


class LexiconTests(unittest.TestCase):
    def test_shipped_lexicon_is_consistent(self):
        lexicon = Lexicon.load()
        self.assertGreater(len(lexicon.domains), 20)
        for domain in lexicon.domains.values():
            self.assertTrue(domain.terms, domain.id)
            self.assertTrue(domain.anchors, domain.id)
            for prefix in domain.prefixes:
                self.assertTrue(prefix.endswith("_"), (domain.id, prefix))
        for prefix, class_name in lexicon.asset_prefixes.items():
            self.assertTrue(prefix.endswith("_") and class_name, prefix)
        self.assertEqual(lexicon.prefix_class("SKM_Quinn"), "SkeletalMesh")  # the longer prefix wins over SK_
        self.assertEqual(lexicon.prefix_class("MI_Rock"), "MaterialInstanceConstant")
        self.assertIsNone(lexicon.prefix_class("Rock"))
        self.assertEqual(lexicon.tool_verb_class("SetVectorParameter"), "modify")
        self.assertEqual(lexicon.tool_verb_class("execute_python"), "run")

    def test_longer_phrases_win_and_nouns_are_not_verbs(self):
        lexicon = Lexicon.load()
        self.assertEqual(set(lexicon.match_domains("create a behavior tree".split())), {"ai"})  # not terrain, despite "tree"
        self.assertNotIn("project", lexicon.match_domains("set the value".split()))  # "set" is not "settings"
        self.assertIn("project", lexicon.match_domains("open the project settings".split()))
        self.assertEqual(max(lexicon.match_verbs("disconnect the pins".split()), key=lexicon.match_verbs("disconnect the pins".split()).get), "disconnect")


if __name__ == "__main__":
    unittest.main()
