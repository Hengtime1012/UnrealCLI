"""Vector search against BM25 on the labeled requests: ``ucli bench vectors``.

The same requests, labels, scorer and intervals as ``ucli bench routing``, with the text
match swapped. Nothing else about a ranking changes, so a difference is the text match's.

**Two catalogs.** With ``--db`` the tools are those of a real graph, with the engine's
descriptions, and packs are scored as well as rankings. The engine's text cannot be
published, so without ``--db`` the catalog is *names only*: the 1,872 tool names of the
published payload capture and nothing else, no descriptions, parameters or classes. That
run needs no engine and anyone can repeat it, but it is a different and poorer catalog:
its numbers belong next to each other, not next to those of ``ucli bench routing``. The
full router is ranked there too, but without its graph grounding, which has nothing to work
with, and packs are not scored.

**Paired.** Every arm ranks the same requests. Differences come with a percentile bootstrap
interval over requests and, for hits, an exact McNemar test.
"""

from __future__ import annotations

import argparse
import contextlib
import datetime
import json
import os
import random
import tempfile
import time
from typing import Any, Callable, Sequence

from ..catalog import Catalog, Tool, Toolset
from ..graph.build import build_catalog
from ..graph.store import Graph
from ..lexicon import Lexicon
from ..paths import existing_db_path
from ..router import Router, RouterConfig
from ..vectors import MODE_HYBRID, MODE_VECTOR, POOL, VECTOR_WEIGHT, Embedder, MiniLMEmbedder, VectorIndex, VectorRouter, tool_document
from .evalset import EvalItem, file_hash, load_items, provenance, summarize
from .routing import RECALL_AT, Scorer, mcnemar_exact

NAMES_FILE = "evals/results/payload_sizes_ue59.json"
BM25, VECTOR, HYBRID = "BM25", "Vectors", "BM25 + vectors"
ROUTER, ROUTER_VECTORS = "Router", "Router + vectors"
GENERIC = " + generic tools"
DEPTH = 50  # how far down a ranking a right tool still counts, as in ucli bench routing
COMPLETE_AT = 10
SEED = 11
DOC_BLOCK = "VECTORS"


def names_only_graph(path: str, db_path: str = ":memory:") -> Graph:
    """A graph that holds the tool names of a payload capture and no other text."""
    with open(path, encoding="utf-8") as handle:
        names = json.load(handle)["describe_tools_chars"]
    toolsets: dict[str, Toolset] = {}
    for full in sorted(names):
        toolset, short = full.rsplit(".", 1)
        # The title keeps two toolsets' tools of one name from being taken for clones: with
        # no description or parameters there is nothing else to tell them apart by.
        schema = {"type": "object", "title": toolset, "properties": {}}
        toolsets.setdefault(toolset, Toolset(toolset)).tools.append(Tool(full, toolset, short, input_schema=schema))
    graph = Graph(db_path)
    build_catalog(graph, Catalog(toolsets.values()), Lexicon.load())
    graph.commit()
    return graph


class _Remembered:
    """An embedder that embeds each request once, so several arms can share the work."""

    def __init__(self, inner: Embedder) -> None:
        self.inner, self.name, self.dimensions = inner, inner.name, inner.dimensions
        self._seen: dict[str, Sequence[float]] = {}

    def embed_documents(self, texts: Sequence[str]) -> list[Sequence[float]]:
        return self.inner.embed_documents(texts)

    def embed_query(self, text: str) -> Sequence[float]:
        if text not in self._seen:
            self._seen[text] = self.inner.embed_query(text)
        return self._seen[text]


def _mean(values: Sequence[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def paired(first: Sequence[float], second: Sequence[float], samples: int) -> dict[str, Any]:
    """Mean of ``first - second`` over requests, with a 95% bootstrap interval; McNemar for hits."""
    differences = [a - b for a, b in zip(first, second, strict=True)]
    count = len(differences)
    out: dict[str, Any] = {"difference": round(_mean(differences), 4)}
    if samples > 0 and count:
        generator = random.Random(SEED)
        means = sorted(_mean([differences[generator.randrange(count)] for _ in range(count)]) for _ in range(samples))
        out["ci95"] = [round(means[int(0.025 * samples)], 4), round(means[min(samples - 1, int(0.975 * samples))], 4)]
    if set(first) | set(second) <= {0.0, 1.0}:
        gained, lost = differences.count(1.0), differences.count(-1.0)
        out.update(gained=gained, lost=lost, mcnemar_p=round(mcnemar_exact(gained, lost), 4))
    return out


def _percentiles(timings: list[float]) -> dict[str, float]:
    ordered = sorted(timings)
    return {"p50": round(ordered[len(ordered) // 2], 2), "p95": round(ordered[int(len(ordered) * 0.95)], 2)}


def _rank_scores(router: Router, scorer: Scorer, item: EvalItem) -> dict[str, float]:
    """One ranking's metrics for one request, each between 0 and 1."""
    ranked = router.rank_request(router.engine.decide(item.text), limit=DEPTH)
    keys = [str(tool.node.data.get("clone_of") or tool.node.key) for tool in ranked]
    gold = scorer.keys(item.gold_any)
    rank = next((place for place, key in enumerate(keys, start=1) if key in gold), None)
    scores = {f"recall@{k}": float(rank is not None and rank <= k) for k in RECALL_AT}
    scores["mrr"] = 1.0 / rank if rank else 0.0
    scores[f"complete@{COMPLETE_AT}"] = float(item.satisfied_by(set(keys[:COMPLETE_AT]), scorer.clone_key))
    return scores


def evaluate(graph: Graph, items: list[EvalItem], index: VectorIndex, embedder: Embedder, *, packs: bool, samples: int = 2000) -> dict[str, Any]:
    """Every arm on every scorable request. ``packs`` also scores the packs a model would get."""
    scorer = Scorer(graph)
    scored: list[EvalItem] = []
    invalid = 0  # a label names a tool this catalog does not have
    for item in items:
        if not item.needs_tools:
            continue
        if not scorer.keys(item.gold_any) or (item.multi_step and len(scorer.keys(item.gold_all)) < len(set(item.gold_all))):
            invalid += 1
            continue
        scored.append(item)
    if not scored:
        raise SystemExit("no request can be scored: none of the labels names a tool of this catalog")
    shared = _Remembered(embedder)
    text_only = RouterConfig.lexical_only
    arms: dict[str, Router] = {
        BM25: Router(graph, scorer.lexicon, text_only()),
        VECTOR: VectorRouter(graph, index, shared, scorer.lexicon, text_only(), mode=MODE_VECTOR),
        HYBRID: VectorRouter(graph, index, shared, scorer.lexicon, text_only(), mode=MODE_HYBRID),
        ROUTER: Router(graph, scorer.lexicon),
        ROUTER_VECTORS: VectorRouter(graph, index, shared, scorer.lexicon, mode=MODE_HYBRID),
    }
    rows = {name: [_rank_scores(router, scorer, item) for item in scored] for name, router in arms.items()}
    results: dict[str, Any] = {"scored": len(scored), "invalid_labels": invalid}
    comparisons = [(VECTOR, BM25), (HYBRID, BM25), (ROUTER_VECTORS, ROUTER)]
    if packs:
        generic = {str(node.data.get("clone_of") or node.key) for node in scorer.generic_tools()}
        sizes: dict[str, list[int]] = {}
        for name, router in arms.items():
            sizes[name] = []
            with_generic = [dict(row) for row in rows[name]]
            for item, row, both in zip(scored, rows[name], with_generic, strict=True):
                result = router.route(item.text)
                keys = {str(tool.node.data.get("clone_of") or tool.node.key) for tool in result.tools}
                row.update({key: float(value) for key, value in scorer.score_pack(item, keys).items()})
                both.update({key: float(value) for key, value in scorer.score_pack(item, keys | generic).items()})
                sizes[name].append(len(result.pack))
            if name in (BM25, VECTOR, HYBRID):
                rows[name + GENERIC] = [{key: value for key, value in row.items() if key.startswith("pack_")} for row in with_generic]
        results["pack_chars_mean"] = {name: round(_mean([size for size in values if size])) for name, values in sizes.items()}
        comparisons += [(VECTOR + GENERIC, BM25 + GENERIC), (HYBRID + GENERIC, BM25 + GENERIC), (ROUTER_VECTORS, HYBRID + GENERIC)]
    results["arms"] = {name: {key: round(_mean([row[key] for row in table]), 4) for key in table[0]} for name, table in rows.items()}
    results["paired"] = {
        f"{first} - {second}": {key: paired([row[key] for row in rows[first]], [row[key] for row in rows[second]], samples) for key in rows[first][0] if key in rows[second][0]}
        for first, second in comparisons
    }
    return results


def measure_latency(graph: Graph, items: list[EvalItem], index: VectorIndex, embedder: Embedder) -> dict[str, Any]:
    """Milliseconds per request, one request at a time in a warm process, and each step's share."""
    texts = [item.text for item in items if item.text.strip()]
    lexicon = Lexicon.load()
    text_only = RouterConfig.lexical_only()

    def timed(run: Callable[[str], Any]) -> dict[str, float]:
        run(texts[0])
        timings = []
        for text in texts:
            started = time.perf_counter()
            run(text)
            timings.append((time.perf_counter() - started) * 1000.0)
        return _percentiles(timings)

    embedded = {text: embedder.embed_query(text) for text in texts}
    routers = {
        BM25: Router(graph, lexicon, text_only),
        VECTOR: VectorRouter(graph, index, embedder, lexicon, text_only, mode=MODE_VECTOR),
        HYBRID: VectorRouter(graph, index, embedder, lexicon, text_only, mode=MODE_HYBRID),
    }

    def ranked(router: Router) -> Callable[[str], Any]:
        decisions = {text: router.engine.decide(text) for text in texts}  # the same for every arm: not timed
        return lambda text: router.rank(decisions[text], limit=COMPLETE_AT)

    return {
        "requests": len(texts),
        "embed_request": timed(embedder.embed_query),
        "search_index": timed(lambda text: index.search(embedded[text], POOL)),
        **{name: timed(ranked(router)) for name, router in routers.items()},
    }


def run_vectors_command(args: argparse.Namespace) -> int:
    if args.doc:
        return _write_doc(args.doc, args.result or [])
    if not args.eval:
        raise SystemExit("ucli bench vectors needs --eval, or --doc with --result")
    items = load_items(args.eval, args.split)
    if not items:
        raise SystemExit(f"no items in split {args.split!r} of {args.eval}")
    started = time.perf_counter()
    embedder = MiniLMEmbedder()
    load_ms = (time.perf_counter() - started) * 1000.0
    with tempfile.TemporaryDirectory(prefix="ucli_vectors_") as folder, contextlib.ExitStack() as opened:
        if args.db:
            graph = opened.enter_context(Graph(existing_db_path(args.db), readonly=True))
        else:
            graph = opened.enter_context(names_only_graph(args.names, os.path.join(folder, "names.db")))
        path = os.path.join(folder, "bench.vectors.db")
        started = time.perf_counter()
        index = opened.enter_context(VectorIndex.build(graph, embedder, path))
        build_seconds = time.perf_counter() - started
        results = evaluate(graph, items, index, embedder, packs=bool(args.db), samples=args.bootstrap)
        results["latency_ms"] = measure_latency(graph, items, index, embedder)
        results["index"] = {
            "tools": index.meta["tools"],
            "dimensions": index.meta["dimensions"],
            "vector_index_bytes": os.path.getsize(path),
            "graph_bytes": os.path.getsize(graph.path),
            "build_seconds": round(build_seconds, 1),
            "model_load_ms": round(load_ms),
            "mean_document_chars": round(_mean([len(tool_document(node)) for node in graph.nodes("tool")])),
        }
        engine = graph.get_meta("engine_version")
    produced = provenance()
    package = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
    produced["measurement_sha256_16"] = {name: file_hash(os.path.join(package, *name.split("/"))) for name in ("vectors.py", "bench/vectors.py", "bench/evalset.py", "graph/build.py", "graph/query.py")}
    results["meta"] = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "catalog": "engine catalog" if args.db else "names only",
        "engine_version": engine if args.db else None,
        "names_file": None if args.db else {"name": os.path.basename(args.names), "sha256_16": file_hash(args.names)},
        "eval_file": os.path.basename(args.eval),
        "eval_hash": file_hash(args.eval),
        "split": args.split,
        "eval": summarize(items),
        "model": embedder.name,
        "vector_weight": VECTOR_WEIGHT,
        "pool": POOL,
        "bootstrap_samples": args.bootstrap,
        "produced_by": produced,
        "note": "Retrieval only. No language model was called; task success was not measured.",
    }
    print(render_result(results))
    if args.out:
        with open(args.out, "w", encoding="utf-8", newline="\n") as handle:
            json.dump(results, handle, indent=1)
            handle.write("\n")
        print(f"wrote {args.out}")
    return 0


# -- the page ------------------------------------------------------------------------------


def _percent(value: float | None) -> str:
    return "-" if value is None else f"{100 * value:.1f}%"


def _points(entry: dict[str, Any]) -> str:
    low, high = entry.get("ci95") or (None, None)
    interval = f" ({100 * low:+.1f} to {100 * high:+.1f})" if low is not None else ""
    return f"{100 * entry['difference']:+.1f}{interval}"


def _table(results: dict[str, Any], metrics: list[tuple[str, str]], arms: list[str], pairs: list[tuple[str, str]]) -> list[str]:
    shown = [name for name in arms if name in results["arms"]]
    versus = [(first, second) for first, second in pairs if f"{first} - {second}" in results["paired"]]
    lines = [
        "| | " + " | ".join(shown) + " | " + " | ".join(f"{first} minus {second} (95% interval)" for first, second in versus) + " |",
        "|---|" + "---:|" * (len(shown) + len(versus)),
    ]
    for key, label in metrics:
        cells = [f"{results['arms'][name][key]:.3f}" if key == "mrr" else _percent(results["arms"][name].get(key)) for name in shown]
        cells += [_points(results["paired"][f"{first} - {second}"][key]) for first, second in versus]
        lines.append(f"| {label} | " + " | ".join(cells) + " |")
    return lines


def render_result(results: dict[str, Any]) -> str:
    """One result file as Markdown; differences are in points (hundredths for the rank measure)."""
    meta, index, latency = results["meta"], results["index"], results["latency_ms"]
    names_only = meta["catalog"] == "names only"
    where = "names-only catalog" if names_only else f"engine catalog, `{meta['engine_version']}`"
    lines = [f"### {meta['split'].capitalize()}: {results['scored']} requests, {where}", ""]
    metrics = [("recall@1", "Right tool first"), ("recall@5", "Right tool in the first 5"), ("recall@10", "Right tool in the first 10"), ("mrr", "Mean reciprocal rank"), ("complete@10", "All needed tools in the first 10")]
    lines += _table(results, metrics, [BM25, VECTOR, HYBRID], [(VECTOR, BM25), (HYBRID, BM25)])
    lines += [""] + _table(results, metrics, [ROUTER, ROUTER_VECTORS], [(ROUTER_VECTORS, ROUTER)])
    if not names_only:
        packs = [("pack_hit", "Pack hit"), ("pack_complete", "Pack complete")]
        lines += [""] + _table(results, packs, [BM25 + GENERIC, VECTOR + GENERIC, HYBRID + GENERIC], [(VECTOR + GENERIC, BM25 + GENERIC), (HYBRID + GENERIC, BM25 + GENERIC)])
        lines += [""] + _table(results, packs, [ROUTER, ROUTER_VECTORS], [(ROUTER_VECTORS, ROUTER)])
        lines += ["", "Mean pack characters: " + ", ".join(f"{name} {size:,}" for name, size in results["pack_chars_mean"].items()) + "."]
    timing = ", ".join(f"{name} {latency[name]['p50']:.1f}" for name in (BM25, VECTOR, HYBRID))
    lines += [
        "",
        f"Median milliseconds to rank one request in a warm process: {timing}. Of a vector ranking, embedding the request takes {latency['embed_request']['p50']:.1f} and the index search {latency['search_index']['p50']:.1f}. "
        f"The index holds {index['tools']:,} vectors of {index['dimensions']} dimensions in {index['vector_index_bytes'] / 1e6:.1f} MB, next to a graph of {index['graph_bytes'] / 1e6:.1f} MB; "
        f"building it took {index['build_seconds']:.0f} s and loading the model {index['model_load_ms']:,} ms.",
    ]
    return "\n".join(lines)


def render_block(results: list[dict[str, Any]]) -> str:
    return "\n\n".join(render_result(result) for result in results)


def _write_doc(path: str, result_paths: list[str]) -> int:
    from .report import replace_block

    results = []
    for result_path in result_paths:
        with open(result_path, encoding="utf-8") as handle:
            results.append(json.load(handle))
    with open(path, encoding="utf-8", newline="") as handle:
        text = handle.read()
    with open(path, "w", encoding="utf-8", newline="") as handle:
        handle.write(replace_block(text, DOC_BLOCK, render_block(results)))
    print(f"wrote the {DOC_BLOCK} block of {path} from {len(results)} result files")
    return 0
