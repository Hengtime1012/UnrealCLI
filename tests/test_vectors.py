"""Vector search: the index, the blend, the router on top of it, the commands and the benchmark.

Most tests embed with ``TopicEmbedder``, a stand-in that knows a few topics, on the invented
catalog, so they need ``sqlite-vec`` but no model. They skip themselves where the ``vectors``
extra is not installed; the tests of what happens without it always run. The one test on the
real model runs only where the model has been downloaded.
"""

from __future__ import annotations

import contextlib
import hashlib
import importlib.util
import io
import json
import os
import re
import sqlite3
import tarfile
import tempfile
import unittest
from pathlib import Path
from typing import Sequence
from unittest import mock

from tests import fixtures
from ucli import cli, vectors
from ucli.bench import vectors as bench
from ucli.bench.evalset import EvalItem
from ucli.graph.build import build_database
from ucli.graph.store import Graph, Node
from ucli.router import Router, RouterConfig
from ucli.vectors import MODE_HYBRID, MODE_VECTOR, VectorIndex, VectorRouter, VectorsUnavailable, blend, scale, tool_document

REPO = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
RESULTS = os.path.join(REPO, "evals", "results")
PAGE = os.path.join(REPO, "docs", "vector-search.md")
NAMES = os.path.join(RESULTS, "payload_sizes_ue59.json")

HAS_SQLITE_VEC = importlib.util.find_spec("sqlite_vec") is not None and hasattr(sqlite3.Connection, "enable_load_extension")
HAS_MODEL_EXTRA = all(importlib.util.find_spec(name) is not None for name in ("onnxruntime", "tokenizers", "numpy"))
needs_index = unittest.skipUnless(HAS_SQLITE_VEC, "needs the vectors extra (sqlite-vec)")
needs_model = unittest.skipUnless(HAS_SQLITE_VEC and HAS_MODEL_EXTRA and vectors.model_present(), "needs the vectors extra and the downloaded model")

# A request in the words of one side of a row should find tools in the words of the other.
TOPICS = (
    {"finish", "gloss", "shiny", "polish", "buff"},
    {"create", "creates", "new", "brew", "mix"},
    {"delete", "deletes", "bin", "trash"},
    {"node", "nodes", "wire", "connect", "connects"},
)


class TopicEmbedder:
    """Counts the words of each topic, plus a constant so that no text has length zero."""

    name = "topics"
    dimensions = len(TOPICS) + 1

    def __init__(self) -> None:
        self.queries = 0

    def _embed(self, text: str) -> list[float]:
        words = re.findall(r"[a-z]+", text.lower())
        return [float(sum(word in topic for word in words)) for topic in TOPICS] + [0.1]

    def embed_documents(self, texts: Sequence[str]) -> list[Sequence[float]]:
        return [self._embed(text) for text in texts]

    def embed_query(self, text: str) -> Sequence[float]:
        self.queries += 1
        return self._embed(text)


class ScoreTests(unittest.TestCase):
    """The arithmetic, which needs nothing installed."""

    def test_scale_stretches_a_narrow_band_over_the_whole_range(self):
        self.assertEqual(scale([(1, 0.75), (2, 0.625), (3, 0.5)]), {1: 1.0, 2: 0.5})
        self.assertEqual(scale([(1, 0.6), (2, 0.6)]), {1: 1.0, 2: 1.0})
        self.assertEqual(scale([]), {})

    def test_blend_rewards_agreement_and_keeps_what_one_side_found(self):
        mixed = blend({1: 1.0, 2: 0.8}, {2: 0.8, 3: 1.0}, weight=0.5)
        self.assertEqual(max(mixed, key=lambda key: mixed[key]), 2)
        self.assertEqual(mixed[2], 1.0)
        self.assertAlmostEqual(mixed[1], 0.625)
        self.assertAlmostEqual(mixed[3], 0.625)

    def test_blend_lets_one_side_decide_when_the_other_found_nothing(self):
        self.assertEqual(blend({}, {3: 1.0, 4: 0.2}), {3: 1.0, 4: 0.2})
        self.assertEqual(blend({1: 1.0}, {}), {1: 1.0})
        self.assertEqual(blend({}, {}), {})

    def test_blend_weight_moves_between_the_two(self):
        lexical, semantic = {1: 1.0, 2: 0.4}, {1: 0.4, 2: 1.0}
        self.assertGreater(blend(lexical, semantic, 0.2)[1], blend(lexical, semantic, 0.2)[2])
        self.assertLess(blend(lexical, semantic, 0.8)[1], blend(lexical, semantic, 0.8)[2])

    def test_a_tool_is_embedded_as_words_with_its_topic_and_description(self):
        node = Node(1, "tool", "demo.PaintTools.SetFinish", "SetFinish", {"short": "SetFinish", "toolset": "demo.PaintTools", "description": "Sets a\n  finish value."})
        self.assertEqual(tool_document(node), "set finish (paint): Sets a finish value.")
        node.data["description"] = ""
        self.assertEqual(tool_document(node), "set finish (paint)")

    def test_the_index_goes_next_to_the_graph_under_an_ignored_name(self):
        self.assertEqual(vectors.default_index_path(os.path.join("a", "graph.db")), os.path.join("a", "graph.vectors.db"))


class WithoutTheExtraTests(unittest.TestCase):
    """The core does not need the extra, and asking for vectors without it says what to do."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.folder = folder.name
        self.db = os.path.join(self.folder, "graph.db")
        build_database(fixtures.snapshot(), self.db)

    def run_cli(self, *argv: str) -> tuple[int, str, str]:
        out, err = io.StringIO(), io.StringIO()
        with contextlib.redirect_stdout(out), contextlib.redirect_stderr(err):
            try:
                code = cli.main(list(argv))
            except SystemExit as stop:
                code = stop.code if isinstance(stop.code, int) else 1
                err.write("" if isinstance(stop.code, int) else str(stop.code))
        return code, out.getvalue(), err.getvalue()

    def test_a_missing_package_names_the_install_command(self):
        with mock.patch.dict("sys.modules", {"sqlite_vec": None}):
            with contextlib.closing(sqlite3.connect(":memory:")) as db, self.assertRaisesRegex(VectorsUnavailable, r"unrealcli\[vectors\]"):
                vectors._load_extension(db)

    def test_a_missing_index_names_the_build_command(self):
        code, out, err = self.run_cli("route", "--vectors", "--db", self.db, "set the gloss on PT_Red to 0.8")
        self.assertEqual((code, out), (1, ""))
        self.assertIn("ucli vectors build", err)

    def test_a_missing_model_names_the_build_command(self):
        with self.assertRaisesRegex(VectorsUnavailable, "ucli vectors build"):
            vectors.MiniLMEmbedder(self.folder)

    def test_bm25_search_works_without_the_extra(self):
        code, out, _err = self.run_cli("vectors", "search", "--mode", "bm25", "--db", self.db, "-k", "3", "--json", "set the gloss finish")
        self.assertEqual(code, 0)
        self.assertEqual(json.loads(out)[0]["name"], "demo.PaintTools.SetFinish")

    def test_the_words_may_follow_the_options(self):
        # Python 3.11's argparse gives up on optional words after an option, so they are required.
        code, out, _err = self.run_cli("vectors", "search", "--mode", "bm25", "-k", "1", "--db", self.db, "set", "the", "gloss", "finish")
        self.assertEqual(code, 0)
        self.assertIn("demo.PaintTools.SetFinish", out)

    def test_the_command_checks_its_words(self):
        for argv in (("search",), ("build", "stray"), ()):
            code, _out, err = self.run_cli("vectors", *argv)
            self.assertEqual(code, 2)
            self.assertIn("ucli", err)


class DownloadTests(unittest.TestCase):
    """The download is checked before anything is unpacked. A file URL stands in for the network."""

    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.root = Path(folder.name)
        self.archive = self.root / "onnx.tar.gz"
        with tarfile.open(self.archive, "w:gz") as tar:
            for name in ("onnx/model.onnx", "onnx/tokenizer.json", "onnx/vocab.txt", "../outside.txt"):
                data = name.encode()
                member = tarfile.TarInfo(name)
                member.size = len(data)
                tar.addfile(member, io.BytesIO(data))
        self.sha256 = hashlib.sha256(self.archive.read_bytes()).hexdigest()
        self.target = self.root / "models" / "m"

    def test_only_the_two_files_the_embedder_reads_are_unpacked(self):
        vectors.download_model(str(self.target), self.archive.as_uri(), self.sha256)
        self.assertEqual(sorted(path.name for path in self.target.iterdir()), ["model.onnx", "tokenizer.json"])
        self.assertEqual([path.name for path in self.target.parent.iterdir()], ["m"])  # no scratch folder left
        self.assertFalse((self.root / "outside.txt").exists())
        self.assertTrue(vectors.model_present(str(self.target)))

    def test_a_file_with_another_hash_installs_nothing(self):
        with self.assertRaisesRegex(VectorsUnavailable, "not the expected model"):
            vectors.download_model(str(self.target), self.archive.as_uri(), "0" * 64)
        self.assertFalse(self.target.exists())

    def test_a_failed_download_says_how_to_go_on(self):
        with self.assertRaisesRegex(VectorsUnavailable, vectors.MODEL_ENV):
            vectors.download_model(str(self.target), (self.root / "missing").as_uri(), self.sha256)


@needs_index
class IndexTests(unittest.TestCase):
    def setUp(self) -> None:
        folder = tempfile.TemporaryDirectory()
        self.addCleanup(folder.cleanup)
        self.db = os.path.join(folder.name, "graph.db")
        self.path = vectors.default_index_path(self.db)
        build_database(fixtures.snapshot(), self.db)
        self.graph = Graph(self.db, readonly=True)
        self.addCleanup(self.graph.close)
        self.embedder = TopicEmbedder()

    def build(self) -> VectorIndex:
        index = VectorIndex.build(self.graph, self.embedder, self.path)
        self.addCleanup(index.close)
        return index

    def router(self, mode: str = MODE_HYBRID, config: RouterConfig | None = None) -> VectorRouter:
        index = VectorIndex.build(self.graph, self.embedder)  # in memory: Windows does not replace a file that is open
        self.addCleanup(index.close)
        return VectorRouter(self.graph, index, self.embedder, config=config, mode=mode)

    def test_every_tool_is_stored_once_and_found_nearest_to_itself(self):
        index = self.build()
        nodes = list(self.graph.nodes("tool"))
        self.assertEqual(index.meta["tools"], len(nodes))
        everything = index.search(self.embedder.embed_query("gloss"), 1000)
        self.assertEqual(sorted(name for name, _similarity in everything), sorted(node.key for node in nodes))
        for node in nodes:
            found = index.search(self.embedder.embed_query(tool_document(node)), len(nodes))
            self.assertAlmostEqual(dict(found)[node.key], max(similarity for _name, similarity in found), places=5)

    def test_search_returns_cosine_similarity_nearest_first(self):
        found = self.build().search(self.embedder.embed_query("polish it"), 5)
        self.assertEqual(len(found), 5)
        self.assertEqual([value for _name, value in found], sorted((value for _name, value in found), reverse=True))
        self.assertTrue(all(-1.0001 <= value <= 1.0001 for _name, value in found))
        self.assertIn("Finish", found[0][0])

    def test_an_index_reopens_from_its_file(self):
        first = self.build().search(self.embedder.embed_query("wire"), 3)
        with VectorIndex.open(self.path) as again:
            again.check(self.graph, self.embedder)
            self.assertEqual(again.search(self.embedder.embed_query("wire"), 3), first)

    def test_rebuilding_replaces_the_file_and_leaves_nothing_behind(self):
        self.build().close()
        self.build().close()
        self.assertEqual(sorted(os.listdir(os.path.dirname(self.db))), ["graph.db", "graph.vectors.db"])

    def test_a_failed_build_keeps_the_index_that_was_there(self):
        self.build().close()
        before = Path(self.path).read_bytes()
        broken = TopicEmbedder()
        broken.dimensions = 3  # not what it returns
        with self.assertRaises(sqlite3.Error):
            VectorIndex.build(self.graph, broken, self.path)
        self.assertEqual(Path(self.path).read_bytes(), before)
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_an_index_another_program_holds_open_is_left_alone(self):
        self.build().close()
        before = Path(self.path).read_bytes()
        with mock.patch.object(vectors, "replace_file", side_effect=PermissionError("in use")), self.assertRaisesRegex(VectorsUnavailable, "has it open"):
            VectorIndex.build(self.graph, self.embedder, self.path)
        self.assertEqual(Path(self.path).read_bytes(), before)
        self.assertFalse(os.path.exists(self.path + ".tmp"))

    def test_an_index_of_another_model_or_catalog_is_refused(self):
        index = self.build()
        other = TopicEmbedder()
        other.name = "another"
        with self.assertRaisesRegex(VectorsUnavailable, "made with topics"):
            index.check(self.graph, other)
        snapshot = fixtures.snapshot()
        snapshot["toolsets"][0]["tools"][0]["description"] = "Says something else now."
        changed = os.path.join(os.path.dirname(self.db), "changed.db")
        build_database(snapshot, changed)
        with Graph(changed, readonly=True) as graph, self.assertRaisesRegex(VectorsUnavailable, "catalog changed"):
            index.check(graph, self.embedder)

    def test_a_file_that_is_no_index_is_refused(self):
        with self.assertRaisesRegex(VectorsUnavailable, "ucli vectors build"):
            VectorIndex.open(self.db)  # a graph has a meta table too, but no vectors
        with open(self.path, "w", encoding="utf-8") as handle:
            handle.write("not a database, and long enough to be read as one " * 40)
        with self.assertRaisesRegex(VectorsUnavailable, "not a vector index"):
            VectorIndex.open(self.path)

    def test_vectors_find_a_tool_that_shares_no_word_with_the_request(self):
        # What the extra is for: neither word is in the catalog or in the vocabulary.
        request = "buff it"
        plain = Router(self.graph, config=RouterConfig.lexical_only())
        self.assertEqual(plain.rank(plain.engine.decide(request)), [])
        for mode in (MODE_VECTOR, MODE_HYBRID):
            router = self.router(mode, RouterConfig.lexical_only())
            self.assertIn("Finish", router.rank(router.engine.decide(request))[0].name, mode)

    def test_what_the_request_rules_out_is_not_searched_for(self):
        router = self.router(MODE_VECTOR, RouterConfig.lexical_only())
        self.assertEqual(router.semantic_scores("polish it, don't delete anything"), router.semantic_scores("polish it,"))
        self.assertEqual(router.semantic_scores("  "), {})

    def test_a_request_is_embedded_once_per_route(self):
        router = self.router()
        router.route("set the gloss on PT_Red to 0.8")
        self.assertEqual(self.embedder.queries, 1)

    def test_the_full_router_keeps_its_grounding_and_pack(self):
        request = "set the gloss on PT_Red to 0.8"
        result = self.router().route(request)
        self.assertEqual(result.tools[0].name, Router(self.graph).route(request).tools[0].name)
        self.assertIn("PT_Red = /Game/Paints/PT_Red.PT_Red", result.pack)

    def test_a_named_asset_is_embedded_as_its_class_when_grounding_is_on(self):
        router = self.router()
        self.assertEqual(router._meaning(router.engine.decide("make PT_Red shinier")), "make paint shinier")
        text_only = self.router(config=RouterConfig.lexical_only())
        self.assertEqual(text_only._meaning(text_only.engine.decide("make PT_Red shinier")), "make PT_Red shinier")

    def test_the_router_stays_silent_where_the_plain_one_does(self):
        self.assertTrue(self.router().route("run the tests and fix what fails").abstain)

    def test_an_unknown_mode_is_refused(self):
        with self.assertRaises(ValueError):
            self.router("fuzzy")

    def test_the_commands_build_search_and_route(self):
        def run(*argv: str) -> str:
            out = io.StringIO()
            with contextlib.redirect_stdout(out), mock.patch.object(vectors, "MiniLMEmbedder", TopicEmbedder), mock.patch.object(vectors, "model_present", lambda: True):
                self.assertEqual(cli.main(list(argv)), 0)
            return out.getvalue()

        self.assertIn("tools with topics", run("vectors", "build", "--db", self.db))
        self.assertIn("Finish", run("vectors", "search", "--mode", "vector", "--db", self.db, "-k", "1", "buff it"))
        self.assertIn("demo.PaintTools", run("route", "--vectors", "--db", self.db, "set the gloss on PT_Red to 0.8"))


class BenchTests(unittest.TestCase):
    def test_paired_difference(self):
        entry = bench.paired([1.0, 1.0, 0.0, 1.0], [0.0, 1.0, 0.0, 0.0], samples=200)
        self.assertEqual((entry["difference"], entry["gained"], entry["lost"], entry["mcnemar_p"]), (0.5, 2, 0, 0.5))
        self.assertLessEqual(entry["ci95"][0], 0.5)
        self.assertGreaterEqual(entry["ci95"][1], 0.5)
        self.assertNotIn("gained", bench.paired([0.5], [0.25], samples=0))

    def test_the_names_only_catalog_holds_every_name_and_no_other_text(self):
        with bench.names_only_graph(NAMES) as graph:
            nodes = list(graph.nodes("tool"))
            self.assertEqual(len(nodes), 1872)
            self.assertEqual({node.data["description"] for node in nodes}, {""})
            self.assertTrue(all(node.data["clone_of"] == node.key for node in nodes))

    @needs_index
    def test_every_arm_is_scored_on_the_same_requests(self):
        with tempfile.TemporaryDirectory() as folder:
            db = os.path.join(folder, "graph.db")
            build_database(fixtures.snapshot(), db)
            items = [
                EvalItem("a", "polish the paint", gold_any=["demo.PaintTools.SetFinish"]),
                EvalItem("b", "delete the paint", gold_any=["demo.PaintTools.DeletePaint"]),
                EvalItem("c", "a label from another catalog", gold_any=["demo.Gone.Tool"]),
                EvalItem("d", "what is a paint", expected_route="none"),
            ]
            with Graph(db, readonly=True) as graph, VectorIndex.build(graph, TopicEmbedder()) as index:
                results = bench.evaluate(graph, items, index, TopicEmbedder(), packs=True, samples=50)
                latency = bench.measure_latency(graph, items, index, TopicEmbedder())
        self.assertEqual((results["scored"], results["invalid_labels"]), (2, 1))
        self.assertEqual(results["arms"][bench.VECTOR]["recall@5"], 1.0)
        self.assertIn("pack_hit", results["paired"][f"{bench.ROUTER_VECTORS} - {bench.ROUTER}"])
        self.assertIn("pack_hit", results["paired"][f"{bench.HYBRID + bench.GENERIC} - {bench.BM25 + bench.GENERIC}"])
        self.assertEqual(latency["requests"], 4)

    def test_the_page_shows_the_committed_results(self):
        with open(PAGE, encoding="utf-8") as handle:
            page = handle.read()
        results = []
        for catalog in ("engine", "names"):  # the engine catalog's files exist once someone with an engine has run it
            for split in ("test", "fresh", "dev"):
                path = os.path.join(RESULTS, f"vectors_{catalog}_{split}.json")
                if os.path.isfile(path):
                    with open(path, encoding="utf-8") as handle:
                        results.append(json.load(handle))
        self.assertTrue(results)
        begin, end = f"<!-- {bench.DOC_BLOCK}:BEGIN -->\n", f"\n<!-- {bench.DOC_BLOCK}:END -->"
        shown = page.split(begin, 1)[1].split(end, 1)[0]
        self.assertEqual(shown, bench.render_block(results), "run: ucli bench vectors --doc docs/vector-search.md --result ... (the page says how)")


@needs_model
class RealModelTests(unittest.TestCase):
    def test_the_model_places_a_paraphrase_near_its_tool(self):
        embedder = vectors.MiniLMEmbedder()
        query, near, far = embedder.embed_documents(["make the glass see-through", "set opacity (material)", "list folders (asset)"])

        def cosine(a: Sequence[float], b: Sequence[float]) -> float:
            return sum(x * y for x, y in zip(a, b, strict=True))

        self.assertEqual(len(query), embedder.dimensions)
        self.assertAlmostEqual(cosine(query, query), 1.0, places=4)
        self.assertGreater(cosine(query, near), cosine(query, far) + 0.1)

    def test_a_text_embeds_the_same_alone_and_padded_in_a_batch(self):
        embedder = vectors.MiniLMEmbedder()
        alone = embedder.embed_query("add a point light")
        batched = embedder.embed_documents(["add a point light", "a much longer request " * 20])[0]
        self.assertLess(max(abs(a - b) for a, b in zip(alone, batched, strict=True)), 1e-4)


if __name__ == "__main__":
    unittest.main()
