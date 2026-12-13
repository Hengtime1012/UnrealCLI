"""Unit tests for ucli.learned and the --learned-url hook in ucli bench routing.

Uses only Python's standard library (``http.server`` mock) and the invented catalog from
``tests/fixtures.py`` — no network, no Unreal Engine, no third-party dependencies.
"""

from __future__ import annotations

import ast
import contextlib
import http.server
import io
import json
import os
import shutil
import sys
import tempfile
import threading
import unittest
import urllib.parse
from typing import Any, Callable

from tests import fixtures
from ucli import cli
from ucli.graph.build import build_database
from ucli.graph.store import Graph
from ucli.learned import (
    DEFAULT_MODEL_URL,
    LearnedRouter,
    LearnedRouterError,
    build_route_payload,
    catalog_map_ref,
    default_model_url,
    resolve_tool_nodes,
)
from ucli.router import Router


class MockLearnedServer:
    """In-process stdlib HTTP server mocking the Inkling-2-Mini /route endpoint."""

    def __init__(
        self,
        handler: Callable[[dict[str, Any], dict[str, list[str]]], tuple[int, Any]],
        *,
        support_batch: bool = False,
    ) -> None:
        self.handler = handler
        self.support_batch = support_batch
        self.requests: list[tuple[str, dict[str, Any]]] = []
        outer = self

        class RequestHandler(http.server.BaseHTTPRequestHandler):
            def do_POST(self) -> None:  # noqa: N802
                length = int(self.headers.get("Content-Length", "0"))
                raw = self.rfile.read(length).decode("utf-8")
                payload = json.loads(raw)
                parsed = urllib.parse.urlparse(self.path)
                query = urllib.parse.parse_qs(parsed.query)
                if parsed.path.endswith("/route_batch"):
                    if not outer.support_batch:
                        self.send_response(404)
                        self.send_header("Content-Length", "0")
                        self.end_headers()
                        return
                    outer.requests.append((self.path, payload))
                    results = []
                    for item in payload.get("payloads") or []:
                        _st, body = outer.handler(item, query)
                        results.append(body)
                    data = json.dumps({"results": results}).encode("utf-8")
                    self.send_response(200)
                    self.send_header("Content-Type", "application/json")
                    self.send_header("Content-Length", str(len(data)))
                    self.end_headers()
                    self.wfile.write(data)
                    return
                outer.requests.append((self.path, payload))
                status, body = outer.handler(payload, query)
                data = body.encode("utf-8") if isinstance(body, str) else json.dumps(body).encode("utf-8")
                self.send_response(status)
                self.send_header("Content-Type", "application/json")
                self.send_header("Content-Length", str(len(data)))
                self.end_headers()
                self.wfile.write(data)

            def log_message(self, format: str, *args: Any) -> None:  # noqa: A002
                pass

        self._server = http.server.ThreadingHTTPServer(("127.0.0.1", 0), RequestHandler)
        self.port = self._server.server_address[1]
        self.url = f"http://127.0.0.1:{self.port}/route"
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()

    def close(self) -> None:
        self._server.shutdown()
        self._server.server_close()
        self._thread.join(timeout=5)


class LearnedRouterTests(unittest.TestCase):
    def setUp(self) -> None:
        self.dir = tempfile.mkdtemp(prefix="ucli_learned_test_")
        self.addCleanup(shutil.rmtree, self.dir, ignore_errors=True)
        self.db_path = os.path.join(self.dir, "graph.db")
        build_database(fixtures.snapshot(), self.db_path)
        self.graph = Graph(self.db_path, readonly=True)
        self.addCleanup(self.graph.close)
        self.lexicon = fixtures.lexicon()

    def test_learned_module_uses_stdlib_only_and_never_imports_unreal(self) -> None:
        import ucli.learned as learned_mod

        with open(learned_mod.__file__, encoding="utf-8") as handle:
            tree = ast.parse(handle.read())
        stdlib = set(sys.stdlib_module_names)
        for node in ast.walk(tree):
            if isinstance(node, ast.Import):
                for alias in node.names:
                    root = alias.name.split(".")[0]
                    self.assertNotEqual(root, "unreal")
                    self.assertIn(root, stdlib | {"ucli"})
            elif isinstance(node, ast.ImportFrom) and node.level == 0 and node.module:
                root = node.module.split(".")[0]
                self.assertNotEqual(root, "unreal")
                self.assertIn(root, stdlib | {"ucli"})

    def test_default_model_url_respects_explicit_and_env(self) -> None:
        old_model = os.environ.pop("UCLI_MODEL_URL", None)
        old_learned = os.environ.pop("UCLI_LEARNED_URL", None)
        self.addCleanup(lambda: old_model is not None and os.environ.__setitem__("UCLI_MODEL_URL", old_model))
        self.addCleanup(lambda: old_learned is not None and os.environ.__setitem__("UCLI_LEARNED_URL", old_learned))

        self.assertEqual(default_model_url(), DEFAULT_MODEL_URL)
        os.environ["UCLI_MODEL_URL"] = "http://127.0.0.1:9999/route"
        self.assertEqual(default_model_url(), "http://127.0.0.1:9999/route")
        self.assertEqual(default_model_url("http://127.0.0.1:7777/r"), "http://127.0.0.1:7777/r")
        os.environ.pop("UCLI_MODEL_URL", None)

    def test_payload_grounds_entities_classes_shortlist_and_map_ref(self) -> None:
        base_router = Router(self.graph, self.lexicon)
        payload, decision, shortlist = build_route_payload(self.graph, base_router, "make PT_Lacquer shinier")
        self.assertEqual(payload["version"], 1)
        self.assertEqual(payload["request"], "make PT_Lacquer shinier")
        self.assertEqual(len(payload["decision"]["entities"]), 1)
        ent = payload["decision"]["entities"][0]
        self.assertEqual(ent["text"], "PT_Lacquer")
        self.assertEqual(ent["class"], "GlossyPaint")
        self.assertIn("Paint", ent["superclasses"])
        self.assertIn("Surface", ent["superclasses"])
        self.assertLessEqual(len(payload["shortlist"]), 25)
        self.assertGreater(len(shortlist), 0)
        self.assertIn("demo.PaintTools", payload["toolset_rosters"])
        self.assertIn("SetFinish", payload["toolset_rosters"]["demo.PaintTools"])
        ref = catalog_map_ref(self.graph)
        self.assertEqual(payload["map_ref"], ref)
        self.assertEqual(ref["toolsets"], 5)
        self.assertEqual(ref["tools"], 19)

    def test_tools_route_verifies_tools_strips_hallucinations_and_builds_compact_pack(self) -> None:
        def respond(payload: dict[str, Any], _query: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
            return 200, {
                "route": "tools",
                "tools": [
                    "demo.PaintTools.SetFinish",
                    "demo.InventedToolset.FakeTool",  # must be dropped
                    "ListFinishes",  # unambiguous short name resolves via shortlist/roster
                    "demo.PaintTools.SetFinish",  # duplicate dropped
                ],
                "reason": "matched finish edit",
            }

        server = MockLearnedServer(respond)
        self.addCleanup(server.close)

        router = LearnedRouter(self.graph, self.lexicon, url=server.url, fallback_to_lexical=False, cache=True)
        ranking = router.rank_request(router.engine.decide("make PT_Red shinier"), limit=10)
        result = router.route("make PT_Red shinier")

        # Cache ensures only one HTTP call across rank_request + route for the same prompt.
        self.assertEqual(len(server.requests), 1)
        tool_names = [t.name for t in result.tools]
        self.assertEqual(tool_names[:2], ["demo.PaintTools.SetFinish", "demo.PaintTools.ListFinishes"])
        self.assertEqual(ranking[0].name, "demo.PaintTools.SetFinish")
        self.assertEqual(ranking[1].name, "demo.PaintTools.ListFinishes")
        self.assertIn("SetFinish(paint: ref<Paint>", result.pack)
        self.assertIn("PT_Red = /Game/Paints/PT_Red.PT_Red", result.pack)
        self.assertNotIn("FakeTool", result.pack)
        self.assertFalse(result.abstain)

    def test_recovers_truncated_json_and_resolves_toolset_suffix(self) -> None:
        raw_trunc = '{"route":"tools","tools":["wrongprefix.PaintTools.SetFinish","demo.PaintTools.ListFin'

        def respond(_payload: dict[str, Any], _query: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
            return 200, {"route": "none", "tools": [], "format_ok": False, "finish_reason": "length", "raw_text": raw_trunc}

        server = MockLearnedServer(respond)
        self.addCleanup(server.close)
        router = LearnedRouter(self.graph, self.lexicon, url=server.url, fallback_to_lexical=False)
        res = router.route("make PT_Red shinier")
        self.assertFalse(res.abstain)
        tool_names = [t.name for t in res.tools]
        self.assertEqual(tool_names[0], "demo.PaintTools.SetFinish")
        # Read-before-write inspector ListFinishes automatically attached for write primary tool.
        self.assertIn("demo.PaintTools.ListFinishes", tool_names)

    def test_graph_route_answers_from_graph_with_live_check_tool(self) -> None:
        def respond(payload: dict[str, Any], _query: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
            self.assertTrue(payload["decision"]["graph_answerable"])
            return 200, {"route": "graph", "tools": ["demo.LibraryTools.GetReferencers"]}

        server = MockLearnedServer(respond)
        self.addCleanup(server.close)

        router = LearnedRouter(self.graph, self.lexicon, url=server.url, fallback_to_lexical=False)
        result = router.route("what uses TX_Grain?")
        self.assertIsNotNone(result.answer)
        self.assertIn("referenced by 2 assets", result.pack)
        self.assertEqual([t.name for t in result.tools], ["demo.LibraryTools.GetReferencers"])
        self.assertEqual(result.tools[0].role, "context")

    def test_none_route_abstains_silently(self) -> None:
        server = MockLearnedServer(lambda _p, _q: (200, {"route": "none", "tools": []}))
        self.addCleanup(server.close)

        router = LearnedRouter(self.graph, self.lexicon, url=server.url, fallback_to_lexical=False)
        result = router.route("what is a machine graph?")
        self.assertTrue(result.abstain)
        self.assertEqual(result.pack, "")
        self.assertEqual(result.tools, [])

    def test_resolve_tool_nodes_deduplicates_clones(self) -> None:
        # GraphTools.ConnectNodes and GraphSubsystem.ConnectNodes are clones in fixtures.
        nodes = resolve_tool_nodes(self.graph, ["demo.GraphTools.ConnectNodes", "demo.GraphSubsystem.ConnectNodes"])
        self.assertEqual(len(nodes), 1)
        self.assertEqual(nodes[0].key, "demo.GraphTools.ConnectNodes")

    def test_unreachable_or_bad_server_raises_or_falls_back(self) -> None:
        strict = LearnedRouter(self.graph, self.lexicon, url="http://127.0.0.1:9/route", timeout=1.0, fallback_to_lexical=False)
        with self.assertRaises(LearnedRouterError):
            strict.route("make PT_Red shinier")

        fallback = LearnedRouter(self.graph, self.lexicon, url="http://127.0.0.1:9/route", timeout=1.0, fallback_to_lexical=True)
        res = fallback.route("make PT_Red shinier")
        self.assertIn("demo.PaintTools", res.pack)
        self.assertTrue(any("fell back to lexical router" in r for r in res.decision.reasons))

        bad_json_server = MockLearnedServer(lambda _p, _q: (200, "not-valid-json"))
        self.addCleanup(bad_json_server.close)
        strict_bad = LearnedRouter(self.graph, self.lexicon, url=bad_json_server.url, fallback_to_lexical=False)
        with self.assertRaises(LearnedRouterError):
            strict_bad.route("make PT_Red shinier")

    def test_warm_cache_uses_route_batch_and_falls_back_on_404(self) -> None:
        def respond(_payload: dict[str, Any], _query: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
            return 200, {"route": "tools", "tools": ["demo.PaintTools.SetFinish"], "latency_ms": 12.5}

        batch_server = MockLearnedServer(respond, support_batch=True)
        self.addCleanup(batch_server.close)
        lr = LearnedRouter(self.graph, self.lexicon, url=f"{batch_server.url}?mode=lora_grpo", fallback_to_lexical=False, cache=True)
        count = lr.warm_cache(["make PT_Red shinier", "make PT_Blue shinier"], batch_size=4)
        self.assertEqual(count, 2)
        self.assertEqual(len(batch_server.requests), 1)
        self.assertTrue(batch_server.requests[0][0].startswith("/route_batch?mode=lora_grpo"))
        res = lr.route("make PT_Red shinier")
        self.assertEqual(len(batch_server.requests), 1)  # served from cache
        self.assertEqual(res.tools[0].name, "demo.PaintTools.SetFinish")

        single_server = MockLearnedServer(respond, support_batch=False)
        self.addCleanup(single_server.close)
        lr2 = LearnedRouter(self.graph, self.lexicon, url=single_server.url, fallback_to_lexical=False, cache=True)
        count2 = lr2.warm_cache(["make PT_Red shinier", "make PT_Blue shinier"], batch_size=4)
        self.assertEqual(count2, 2)
        self.assertEqual(len(single_server.requests), 2)  # fell back cleanly to /route on 404

    def test_bench_routing_with_zeroshot_and_lora_grpo_learned_urls(self) -> None:
        # Mock server handles both ?mode=zero_shot (imperfect + write leak) and ?mode=lora_grpo (accurate).
        def respond(payload: dict[str, Any], query: dict[str, list[str]]) -> tuple[int, dict[str, Any]]:
            mode = (query.get("mode") or ["lora_grpo"])[0]
            text = payload["request"].lower()
            if "machine graph" in text:
                return 200, {"route": "none", "tools": []} if mode == "lora_grpo" else {"route": "tools", "tools": ["demo.GraphTools.FindNodes"]}
            if "what uses tx_grain" in text:
                return 200, {"route": "graph", "tools": ["demo.LibraryTools.GetReferencers"]}
            if "list the props" in text:
                if mode == "lora_grpo":
                    return 200, {"route": "tools", "tools": ["demo.StageTools.ListProps"]}
                return 200, {"route": "tools", "tools": ["demo.StageTools.RemoveProp", "demo.StageTools.ListProps"]}
            if "put a new gate" in text:
                if mode == "lora_grpo":
                    return 200, {"route": "tools", "tools": ["demo.GraphTools.AddNode", "demo.GraphTools.ConnectNodes", "demo.GraphTools.CompileMachine"]}
                return 200, {"route": "tools", "tools": ["demo.GraphTools.AddNode"]}
            if "shinier" in text:
                return 200, {"route": "tools", "tools": ["demo.PaintTools.SetFinish"]}
            return 200, {"route": "tools", "tools": ["demo.GraphTools.ConnectNodes"]}

        server = MockLearnedServer(respond)
        self.addCleanup(server.close)

        eval_path = os.path.join(self.dir, "eval.jsonl")
        items = [
            {"id": "l1", "text": "make PT_Red shinier", "slice": "single", "split": "dev", "expected_route": "tools", "gold_any": ["demo.PaintTools.SetFinish"], "access": "write", "asset_reference": "exact_name"},
            {"id": "l2", "text": "wire two nodes together in MC_Crane", "slice": "single", "split": "dev", "expected_route": "tools", "gold_any": ["demo.GraphSubsystem.ConnectNodes"], "access": "write"},
            {"id": "l3", "text": "put a new gate in MC_Crane, connect it and compile", "slice": "multi", "split": "dev", "expected_route": "tools", "gold_any": ["demo.GraphTools.AddNode"], "gold_all": ["demo.GraphTools.AddNode", "demo.GraphTools.ConnectNodes", "demo.GraphTools.CompileMachine"], "access": "write"},
            {"id": "l4", "text": "what uses TX_Grain?", "slice": "lookup", "split": "dev", "expected_route": "graph", "gold_any": ["demo.LibraryTools.GetReferencers"], "access": "read"},
            {"id": "l5", "text": "list the props on the stage", "slice": "inspect", "split": "dev", "expected_route": "tools", "gold_any": ["demo.StageTools.ListProps"], "access": "read"},
            {"id": "l6", "text": "what is a machine graph?", "slice": "conceptual", "split": "dev", "expected_route": "none", "gold_any": [], "access": "none"},
        ]
        with open(eval_path, "w", encoding="utf-8") as handle:
            handle.write("\n".join(json.dumps(item) for item in items) + "\n")

        out_path = os.path.join(self.dir, "routing_learned.json")
        stdout = io.StringIO()
        with contextlib.redirect_stdout(stdout), contextlib.redirect_stderr(io.StringIO()):
            code = cli.main(
                [
                    "bench",
                    "routing",
                    "--eval",
                    eval_path,
                    "--db",
                    self.db_path,
                    "--split",
                    "dev",
                    "--bootstrap",
                    "50",
                    "--learned-url",
                    f"{server.url}?mode=zero_shot",
                    "--learned-url",
                    f"{server.url}?mode=lora_grpo",
                    "--out",
                    out_path,
                ]
            )
        self.assertEqual(code, 0)
        printed = stdout.getvalue()
        self.assertIn("inkling-2-mini (zero-shot)", printed)
        self.assertIn("inkling-2-mini (lora+grpo)", printed)

        with open(out_path, encoding="utf-8") as handle:
            data = json.load(handle)

        zs = data["variants"]["inkling-2-mini (zero-shot)"]
        ft = data["variants"]["inkling-2-mini (lora+grpo)"]
        self.assertEqual(ft["pack_hit"], 1.0)
        self.assertEqual(ft["pack_first_choice"], 1.0)
        self.assertEqual(ft["pack_complete"], 1.0)
        self.assertEqual(ft["recall@5"], 1.0)
        self.assertEqual(ft["mrr"], 1.0)
        self.assertGreater(ft["pack_complete"], zs["pack_complete"])

        # McNemar comparisons computed against full lexical router and zero-shot.
        self.assertIn("inkling-2-mini (lora+grpo) vs full (+ verbs, companions)", data["comparisons"])
        self.assertIn("inkling-2-mini (lora+grpo) vs inkling-2-mini (zero-shot)", data["comparisons"])
        self.assertIn("mcnemar_p", data["comparisons"]["inkling-2-mini (lora+grpo) vs full (+ verbs, companions)"]["pack_complete"])

        # Read-only write-leakage and needs-no-tool abstention tracked per learned variant.
        ft_detail = data["learned"]["inkling-2-mini (lora+grpo)"]
        zs_detail = data["learned"]["inkling-2-mini (zero-shot)"]
        self.assertEqual(ft_detail["routes"]["none"]["silent"], 1.0)
        self.assertEqual(zs_detail["routes"]["none"]["silent"], 0.0)
        self.assertEqual(ft_detail["routes"]["graph"]["answered_from_graph"], 1.0)
        self.assertEqual(ft_detail["acting_tools_on_read_requests"]["first_in_pack"], 0.0)
        self.assertEqual(ft_detail["acting_tools_on_read_requests"]["anywhere_in_pack"], 0.0)
        self.assertGreater(zs_detail["acting_tools_on_read_requests"]["first_in_pack"], 0.0)
        self.assertNotIn("failures", ft_detail)  # never serialize eval text into JSON


if __name__ == "__main__":
    unittest.main()
