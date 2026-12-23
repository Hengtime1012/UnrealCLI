"""``ucli bench`` subcommands."""

from __future__ import annotations

import argparse


def _routing(args: argparse.Namespace) -> int:
    from .routing import run_routing_command

    return run_routing_command(args)


def _vectors(args: argparse.Namespace) -> int:
    from .vectors import run_vectors_command

    return run_vectors_command(args)


def _cost(args: argparse.Namespace) -> int:
    from .costmodel import run_cost_command

    return run_cost_command(args)


def _catalog(args: argparse.Namespace) -> int:
    from .costmodel import run_catalog_command

    return run_catalog_command(args)


def _capture(args: argparse.Namespace) -> int:
    import json

    from ..ue.engine import default_mcp_url
    from .capture import capture_payload_sizes

    url = args.mcp or default_mcp_url()
    print(f"measuring discovery payloads at {url} (about half a minute) ...")
    sizes = capture_payload_sizes(url)
    with open(args.out, "w", encoding="utf-8") as handle:
        json.dump(sizes, handle, indent=1, sort_keys=True)
    print(f"list_toolsets {sizes['list_toolsets_chars']:,} chars; {len(sizes['toolsets'])} toolsets; {len(sizes['describe_tools_chars'])} tools -> {args.out}")
    return 0


def _verify(args: argparse.Namespace) -> int:
    import json

    from ..graph.store import Graph
    from ..paths import existing_db_path
    from ..ue.engine import default_mcp_url
    from .verify import verify_references

    db_path = existing_db_path(args.db)
    url = args.mcp or default_mcp_url()
    print(f"comparing the graph's reference edges with the live Asset Registry at {url} ...")
    with Graph(db_path, readonly=True) as graph:
        result = verify_references(url, graph, limit=args.limit)
    for kind in ("referencers", "dependencies"):
        table = result[kind]
        print(f"{kind}: {table['assets_exact']} of {result['assets_checked']} assets match exactly; {table['live_edges']} live edges, "
              f"{table['missing_in_graph']} missing from the graph, {table['extra_in_graph']} only in the graph")
    stale = result["stale_references"]
    print(f"by design: {result['level_own_placed_actors_left_out']} live referencers are a level's own placed actors, which lookups leave out")
    print(
        f"stale references: {stale['edges']} edges to {stale['targets']} packages the graph marks as not saved in the project; "
        + (f"the engine's Exists tool confirms {stale['confirmed_absent']} absent, {stale['found_to_exist']} present" if stale["checked_with_exists"] else "not confirmed (the Exists tool gave no answer)")
    )
    if stale["listed_by_the_live_tool"] or stale["found_to_exist"]:
        print(
            f"DISAGREEMENT: the engine lists {stale['listed_by_the_live_tool']} of those references among dependencies and finds {stale['found_to_exist']} of the packages: "
            "those stale labels are wrong, and the assets holding them are counted as not matching"
        )
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(result, handle, indent=1)
        print(f"wrote {args.out}")
    return 0


def _report(args: argparse.Namespace) -> int:
    from .report import run_report_command

    return run_report_command(args)


def add_bench_parser(sub: argparse._SubParsersAction) -> None:
    bench = sub.add_parser("bench", help="measure routing quality and modeled cost")
    kinds = bench.add_subparsers(dest="bench_command", required=True)

    routing = kinds.add_parser("routing", help="retrieval quality on a labeled eval set, with ablations")
    routing.add_argument("--eval", required=True, help="eval set (JSON Lines)")
    routing.add_argument("--db")
    routing.add_argument("--split", default="dev", choices=["dev", "test", "fresh", "all"])
    routing.add_argument("--out", help="write the full results as JSON")
    routing.add_argument("--failures", type=int, default=0, help="print this many misses (dev split only)")
    routing.add_argument("--bootstrap", type=int, default=2000)
    routing.add_argument("--hook-latency", type=int, default=0, metavar="N", help="also time the prompt hook end to end, N runs in fresh processes")
    routing.add_argument("--learned-url", action="append", default=None, metavar="URL", help="learned router HTTP endpoint (repeatable; supports LABEL=URL or URL; env: UCLI_LEARNED_URL)")
    routing.add_argument("--learned-label", action="append", default=None, metavar="LABEL", help="optional display label paired with --learned-url (repeatable)")
    routing.set_defaults(run=_routing)

    vectors = kinds.add_parser("vectors", help="vector search against BM25 on the labeled requests (needs the vectors extra)")
    vectors.add_argument("--eval", help="eval set (JSON Lines)")
    vectors.add_argument("--split", default="dev", choices=["dev", "test", "fresh", "all"])
    vectors.add_argument("--db", help="a graph with the engine's descriptions; without it the catalog is tool names only, and no engine is needed")
    vectors.add_argument("--names", default="evals/results/payload_sizes_ue59.json", help="the payload capture the names-only catalog is read from")
    vectors.add_argument("--out", help="write the results as JSON")
    vectors.add_argument("--bootstrap", type=int, default=2000)
    vectors.add_argument("--doc", metavar="PAGE", help="instead of measuring: rewrite the result tables of docs/vector-search.md from --result files")
    vectors.add_argument("--result", action="append", metavar="FILE", help="a result file for --doc (repeatable, in page order)")
    vectors.set_defaults(run=_vectors)

    cost = kinds.add_parser("cost", help="modeled discovery cost per arm over simulated sessions")
    cost.add_argument("--eval", required=True)
    cost.add_argument("--db")
    cost.add_argument("--capture", help="payload sizes JSON measured from a live MCP server (written by: ucli bench capture)")
    cost.add_argument("--warm-prefix", action="store_true", help="assume the harness prefix is already cached when a session starts (default: every session writes it)")
    cost.add_argument("--split", default="test", choices=["dev", "test", "fresh", "all"])
    cost.add_argument("--out")
    cost.add_argument("--chars-per-token", type=float, default=2.5, help="characters per token used to estimate tokens")
    cost.add_argument("--prefix-tokens", type=int, default=20000, help="assumed size of the harness prefix (system prompt and tools)")
    cost.add_argument("--output-tokens", type=int, default=150, help="assumed output tokens per model turn")
    cost.add_argument("--selection-error", type=float, default=0.0, help="chance (0 to 1) that a task first goes down a wrong path when the model picks tools unaided")
    cost.add_argument("--sessions", default="1,5,20", help="requests per simulated session")
    cost.add_argument("--seed", type=int, default=7)
    cost.set_defaults(run=_cost)

    catalog = kinds.add_parser("catalog", help="size of the tool catalog under each way of exposing it")
    catalog.add_argument("--db")
    catalog.add_argument("--capture")
    catalog.add_argument("--out")
    catalog.set_defaults(run=_catalog)

    report = kinds.add_parser("report", help="render the benchmark page from result files")
    report.add_argument("--catalog", default="evals/results/catalog_ue59.json")
    report.add_argument("--routing-test", default="evals/results/routing_test.json")
    report.add_argument("--routing-dev", default="evals/results/routing_dev.json")
    report.add_argument("--routing-fresh", default="evals/results/routing_fresh.json", help="results on requests written after the rules were frozen")
    report.add_argument("--routing-test-first", default="evals/results/first/routing_test.json", help="the first scoring of the test split, with the rules frozen")
    report.add_argument("--routing-fresh-first", default="evals/results/first/routing_fresh.json", help="the first scoring of the fresh split, with the rules frozen")
    report.add_argument("--cost", action="append", help="cost result file (repeat for sensitivity runs; default: the published runs in evals/results/)")
    report.add_argument("--agreement", default="evals/routing/agreement.json")
    report.add_argument("--graph-check", default="evals/results/graph_check_ue59.json", help="result of: ucli bench verify-graph")
    report.add_argument("--pilot-test", default="evals/results/pilot_test.json", help="scored end-to-end pilot on held-out tasks (ucli bench pilot score --split test)")
    report.add_argument("--pilot-dev", default="evals/results/pilot_dev.json", help="scored end-to-end pilot on dev tasks, after the fixes")
    report.add_argument("--pilot-dev-before", default="evals/results/pilot_dev_before.json", help="the same dev tasks, run before the fixes")
    report.add_argument("--pilot-long-test", default="evals/results/pilot_long_test.json", help="scored long sessions on the held-out tasks (ucli bench pilot score-sessions --split test)")
    report.add_argument("--figures", metavar="DIR", help="also draw the figures into DIR (light theme) and embed them in the page")
    report.add_argument("--name-held-out-tasks", action="store_true", help="name the tasks of a pilot on the test split in its per-task table and figure (default: numbered)")
    report.add_argument("--out", required=True)
    report.add_argument("--readme", help="also rewrite the generated blocks (HEADLINE, PILOT, CATALOG, RESULTS) of this README")
    report.set_defaults(run=_report)

    verify = kinds.add_parser("verify-graph", help="compare the graph's reference edges with the live Asset Registry of a running editor")
    verify.add_argument("--mcp", default="", help="MCP URL on this machine (default: UCLI_MCP_URL, else a running editor, else http://127.0.0.1:8000/mcp)")
    verify.add_argument("--db")
    verify.add_argument("--limit", type=int, default=0, help="check only the first N assets")
    verify.add_argument("--out")
    verify.set_defaults(run=_verify)

    capture = kinds.add_parser("capture", help="measure the engine's discovery payload sizes from a running editor")
    capture.add_argument("--mcp", default="", help="MCP URL on this machine (default: UCLI_MCP_URL, else a running editor, else http://127.0.0.1:8000/mcp)")
    capture.add_argument("--out", required=True)
    capture.set_defaults(run=_capture)

    from .pilot_cli import add_pilot_parser

    add_pilot_parser(kinds)

    from .charts import add_charts_parser

    add_charts_parser(kinds)
