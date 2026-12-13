"""Routing quality on a labeled eval set, with baselines and ablations.

For requests whose label names at least one specialized tool, three things are scored on
the pack a model would actually be handed (after the token budget, first-step tools and
companions):

* ``pack hit``: a tool the labelers accepted as a correct first call is in the pack. The
  model can start.
* ``first choice``: the labeler's own first choice is in the pack.
* ``pack complete``: everything the task needs is in the pack, so no discovery is left.
  A multi-step request needs every tool its label lists; a single-step request needs any
  one accepted first call. The cost benchmark uses the same definition.

and two on the ranked list before the pack is assembled: ``recall@K`` and ``MRR``.

**Baselines.** A hit can be bought without retrieving anything: the labels often accept a
generic tool (search the assets, see what is selected) as a correct first call, and the
vocabulary file names exactly those tools. So next to plain BM25 there are two packs that
ignore what was asked: the generic tools alone, and BM25 plus the generic tools on every
request. The router has to beat the second one, at a smaller pack, to have shown anything.

**Ablations.** The full router with one signal removed at a time, plus one variant that
adds clause splitting (off by default). Every variant starts from the number of ranked
tools and the token budget the decision engine chose for the request. The router widens
both by half when a variant's own retrieval is unsure and the intent rules are unsure
too (or the route already is discovery), so a weak variant can end up with a somewhat
larger pack; the pack sizes reported for each variant show it.

Confidence intervals are percentile bootstrap intervals over requests. Requests cluster
by author, so the intervals describe more requests from the same authors, not new ones;
results are also broken out per author.

What is NOT measured here: whether a model, given the pack, completes the task. No model
is called.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import os
import random
import subprocess
import sys
import tempfile
import time
from dataclasses import asdict, replace
from typing import Any, Callable

from ..graph.store import Graph, Node
from ..lexicon import Lexicon
from ..pack import HEADER_CALL, HEADER_CANDIDATES
from ..paths import existing_db_path
from ..router import Router, RouterConfig
from ..signature import LEGEND, TypeTable, render_tool
from ..text import terms
from .evalset import EvalItem, file_hash, load_items, provenance, summarize

RECALL_AT = (1, 3, 5, 8, 10, 15)
FULL = "full (+ verbs, companions)"
BM25 = "bm25 (text only)"
GENERIC_ONLY = "generic tools only (same pack for every request)"
BM25_PLUS_GENERIC = "bm25 + generic tools (on every request)"
BASELINES = (GENERIC_ONLY, BM25, BM25_PLUS_GENERIC)


def variants() -> dict[str, RouterConfig]:
    base = RouterConfig()
    bm25 = RouterConfig.lexical_only()
    return {
        BM25: bm25,
        "+ toolset prior": replace(bm25, use_toolset_prior=True),
        "+ lexicon": replace(bm25, use_toolset_prior=True, use_lexicon=True),
        "+ graph grounding": replace(bm25, use_toolset_prior=True, use_lexicon=True, use_entities=True),
        FULL: base,
        "full - lexicon": replace(base, use_lexicon=False),
        "full - graph grounding": replace(base, use_entities=False),
        "full - toolset prior": replace(base, use_toolset_prior=False),
        "full - verbs": replace(base, use_verbs=False),
        "full - operations": replace(base, use_operations=False),
        "full - generic tools": replace(base, use_generic_tools=False),
        "full - reader companion": replace(base, use_inspector=False),
        "full + clause splitting": replace(base, use_clauses=True),
    }


class Scorer:
    def __init__(self, graph: Graph, lexicon: Lexicon | None = None) -> None:
        self.graph = graph
        self.lexicon = lexicon if lexicon is not None else Lexicon.load()
        self._clone: dict[str, str | None] = {}
        self._doc_terms: dict[str, set[str]] = {}

    def clone_key(self, tool_name: str) -> str | None:
        """The clone group a tool belongs to, or None if the name is not in the catalog."""
        if tool_name not in self._clone:
            node = self.graph.node("tool", tool_name)
            self._clone[tool_name] = str(node.data.get("clone_of") or node.key) if node else None
        return self._clone[tool_name]

    def keys(self, names: list[str]) -> set[str]:
        return {key for key in (self.clone_key(name) for name in names) if key}

    def doc_terms(self, tool_name: str) -> set[str]:
        if tool_name not in self._doc_terms:
            node = self.graph.node("tool", tool_name)
            text = f"{node.data.get('short')} {node.data.get('description')}" if node else ""
            self._doc_terms[tool_name] = set(terms(text))
        return self._doc_terms[tool_name]

    def lexical_overlap(self, item: EvalItem) -> float:
        """Share of the request's terms that appear in its best-matching gold tool's own text."""
        query = set(terms(item.text))
        if not query or not item.gold_any:
            return 0.0
        return max(len(query & self.doc_terms(name)) / len(query) for name in item.gold_any)

    def generic_tools(self) -> list[Node]:
        """Every tool the vocabulary file names outright: first-step tools and the catch-all property tools."""
        names: list[str] = []
        for operation in self.lexicon.operations.values():
            names.extend(operation.tools)
        for group in self.lexicon.generic_tools.values():
            names.extend(group)
        nodes = []
        for name in dict.fromkeys(names):
            node = self.graph.node("tool", name)
            if node is not None:
                nodes.append(node)
        return nodes

    def generic_block_chars(self) -> int:
        """Characters the generic tools take when printed the way a pack prints tools."""
        table = TypeTable()
        lines = []
        for node in self.generic_tools():
            lines.append("  " + render_tool(str(node.data.get("short")), str(node.data.get("description") or ""), node.data.get("input"), node.data.get("output"), str(node.data.get("access") or ""), table).replace("\n", "\n  "))
        lines.extend("  " + line for line in table.render())
        return len("\n".join(lines))

    def score_pack(self, item: EvalItem, pack_keys: set[str]) -> dict[str, Any]:
        gold = self.keys(item.gold_any)
        first_choice = self.clone_key(item.gold_any[0]) if item.gold_any else None
        return {
            "pack_hit": bool(gold & pack_keys),
            "pack_first_choice": first_choice in pack_keys,
            "pack_complete": item.satisfied_by(pack_keys, self.clone_key),
        }

    def score_item(self, router: Router, item: EvalItem) -> dict[str, Any]:
        gold = self.keys(item.gold_any)
        accepted = gold | self.keys(item.gold_all) | self.keys(item.gold_fallback)
        decision = router.engine.decide(item.text)
        ranking = router.rank_request(decision, limit=50)
        ranked_keys = [str(tool.node.data.get("clone_of") or tool.node.key) for tool in ranking]
        result = router.route(item.text)
        pack_keys = {str(tool.node.data.get("clone_of") or tool.node.key) for tool in result.tools}
        top = result.tools[0] if result.tools else None
        acting = [tool for tool in result.tools if tool.node.data.get("access") in ("write", "execute")]
        row: dict[str, Any] = {
            "id": item.id,
            "rank": next((index + 1 for index, key in enumerate(ranked_keys) if key in gold), None),
            "rank_with_fallback": next((index + 1 for index, key in enumerate(ranked_keys) if key in accepted), None),
            "multi": item.multi_step,
            "pack_keys": pack_keys,
            "pack_chars": len(result.pack),
            "pack_tools": len(result.tools),
            "answered_from_graph": result.answer is not None,
            "silent": not result.pack,
            "grounded": result.decision.grounded,
            "intent": result.decision.intent,
            "top_tool": top.name if top else "",
            "top_acts_and_is_not_accepted": bool(top and top.node.data.get("access") in ("write", "execute") and str(top.node.data.get("clone_of") or top.node.key) not in accepted),
            "any_acts_and_is_not_accepted": any(str(tool.node.data.get("clone_of") or tool.node.key) not in accepted for tool in acting),
            "elapsed_ms": result.elapsed_ms,
        }
        row.update(self.score_pack(item, pack_keys))
        return row


def _mean(values: list[float]) -> float:
    return sum(values) / len(values) if values else 0.0


def _share(rows: list[dict[str, Any]], key: str) -> float:
    return _mean([1.0 if row[key] else 0.0 for row in rows])


def _bootstrap(rows: list[dict[str, Any]], metric: Callable[[list[dict[str, Any]]], float], samples: int, seed: int = 11) -> list[float] | None:
    """A 95% percentile interval, or None when it was not computed."""
    if not rows or samples <= 0:
        return None
    generator = random.Random(seed)
    count = len(rows)
    values = sorted(metric([rows[generator.randrange(count)] for _ in range(count)]) for _ in range(samples))
    return [round(values[int(0.025 * samples)], 4), round(values[min(samples - 1, int(0.975 * samples))], 4)]


def mcnemar_exact(only_first: int, only_second: int) -> float:
    """Two-sided exact McNemar p-value for paired hit/miss outcomes."""
    total = only_first + only_second
    if total == 0:
        return 1.0
    smaller = min(only_first, only_second)
    tail = sum(math.comb(total, index) for index in range(smaller + 1)) / (2 ** total)
    return min(1.0, 2.0 * tail)


def recall_at(rows: list[dict[str, Any]], k: int, key: str = "rank") -> float:
    return _mean([1.0 if row[key] is not None and row[key] <= k else 0.0 for row in rows])


def aggregate(rows: list[dict[str, Any]], samples: int, ranked: bool = True) -> dict[str, Any]:
    out: dict[str, Any] = {"n": len(rows)}
    for k in RECALL_AT:
        out[f"recall@{k}"] = round(recall_at(rows, k), 4) if ranked else None
    out["recall@5_ci95"] = _bootstrap(rows, lambda sample: recall_at(sample, 5), samples) if ranked else None
    out["recall@5_with_fallback"] = round(recall_at(rows, 5, "rank_with_fallback"), 4) if ranked else None
    out["mrr"] = round(_mean([1.0 / row["rank"] if row["rank"] else 0.0 for row in rows]), 4) if ranked else None
    multi = [row for row in rows if row["multi"]]
    out["n_multi"] = len(multi)
    for key in ("pack_hit", "pack_first_choice", "pack_complete"):
        out[key] = round(_share(rows, key), 4)
    out["pack_hit_ci95"] = _bootstrap(rows, lambda sample: _share(sample, "pack_hit"), samples)
    out["pack_complete_ci95"] = _bootstrap(rows, lambda sample: _share(sample, "pack_complete"), samples)
    out["pack_complete_multi"] = round(_share(multi, "pack_complete"), 4) if multi else None
    packed = [row for row in rows if row["pack_chars"]]
    out["pack_chars_mean"] = round(_mean([float(row["pack_chars"]) for row in packed]))
    out["pack_tools_mean"] = round(_mean([float(row["pack_tools"]) for row in packed]), 2)
    out["silent"] = round(_share(rows, "silent"), 4)
    return out


def compare(first: list[dict[str, Any]], second: list[dict[str, Any]], key: str) -> dict[str, Any]:
    gained = sum(1 for a, b in zip(first, second) if a[key] and not b[key])
    lost = sum(1 for a, b in zip(first, second) if b[key] and not a[key])
    return {"gained": gained, "lost": lost, "mcnemar_p": mcnemar_exact(gained, lost)}


def _parse_learned_specs(
    raw_urls: list[str] | None,
    raw_labels: list[str] | None = None,
) -> list[tuple[str, str]]:
    """Parse ``--learned-url`` / ``--learned-label`` (or ``UCLI_LEARNED_URL``) into ``[(label, url)]``."""
    urls = list(raw_urls or [])
    if not urls:
        env_url = os.environ.get("UCLI_LEARNED_URL", "").strip()
        if env_url:
            urls = [part.strip() for part in env_url.split(",") if part.strip()]
    labels = list(raw_labels or [])
    specs: list[tuple[str, str]] = []
    used: set[str] = set()
    for index, entry in enumerate(urls):
        explicit_label = labels[index] if index < len(labels) and labels[index] else ""
        if "=" in entry and not entry.startswith(("http://", "https://")):
            prefix, url = entry.split("=", 1)
            label = explicit_label or prefix.strip()
            url = url.strip()
        else:
            url = entry.strip()
            lower = url.lower()
            if explicit_label:
                label = explicit_label
            elif "zero_shot" in lower or "zero-shot" in lower or "zeroshot" in lower:
                label = "inkling-2-mini (zero-shot)"
            elif "lora" in lower or "grpo" in lower:
                label = "inkling-2-mini (lora+grpo)"
            else:
                label = "learned (inkling-2-mini)"
        base = label
        suffix = 2
        while label in used:
            label = f"{base} #{suffix}"
            suffix += 1
        used.add(label)
        specs.append((label, url))
    return specs


def _evaluate_route_behavior(
    router: Router,
    items: list[EvalItem],
    scored_items: list[EvalItem],
    scored_rows: list[dict[str, Any]],
) -> tuple[dict[str, Any], dict[str, Any], dict[str, Any] | None, dict[str, Any] | None]:
    """Compute route-level behavior, read-only write-leakage, no-native-tool and latency."""
    routes: dict[str, Any] = {}
    timings: list[float] = []
    for expected in ("tools", "graph", "none"):
        group = [item for item in items if item.expected_route == expected]
        if not group:
            continue
        outcomes = [router.route(item.text) for item in group]
        timings.extend(outcome.elapsed_ms for outcome in outcomes)
        routes[expected] = {
            "n": len(group),
            "pack_or_answer": round(_mean([1.0 if outcome.pack else 0.0 for outcome in outcomes]), 4),
            "answered_from_graph": round(_mean([1.0 if outcome.answer is not None else 0.0 for outcome in outcomes]), 4),
            "silent": round(_mean([0.0 if outcome.pack else 1.0 for outcome in outcomes]), 4),
            "silent_because_nothing_ties_it_to_unreal": round(_mean([0.0 if outcome.decision.grounded else 1.0 for outcome in outcomes]), 4),
        }
    by_id = {item.id: item for item in scored_items}
    read_only = [row for row in scored_rows if by_id[row["id"]].access == "read"]
    acting = {
        "n": len(read_only),
        "first_in_pack": round(_share(read_only, "top_acts_and_is_not_accepted"), 4),
        "anywhere_in_pack": round(_share(read_only, "any_acts_and_is_not_accepted"), 4),
    }
    missing = [item for item in items if item.no_native_tool]
    no_native: dict[str, Any] | None = None
    if missing:
        outcomes = [router.route(item.text) for item in missing]
        no_native = {
            "n": len(missing),
            "offered_fallback_or_silent": round(_mean([1.0 if (not outcome.pack) or any(tool.role == "fallback" for tool in outcome.tools) else 0.0 for outcome in outcomes]), 4),
        }
    timings.sort()
    latency = {"p50": round(timings[len(timings) // 2], 1), "p95": round(timings[int(len(timings) * 0.95)], 1)} if timings else None
    return routes, acting, no_native, latency


def evaluate(
    graph: Graph,
    items: list[EvalItem],
    samples: int = 2000,
    learned_urls: list[tuple[str, str]] | None = None,
) -> dict[str, Any]:
    scorer = Scorer(graph)
    scored_items = []
    invalid: list[str] = []
    missing_names = {"gold_any": 0, "gold_all": 0, "gold_fallback": 0}
    for item in items:
        for field_name in missing_names:
            missing_names[field_name] += sum(1 for name in getattr(item, field_name) if scorer.clone_key(name) is None)
        if not item.needs_tools:
            continue
        if not scorer.keys(item.gold_any) or (item.multi_step and len(scorer.keys(item.gold_all)) < len(set(item.gold_all))):
            invalid.append(item.id)  # a label names a tool this catalog does not have
            continue
        scored_items.append(item)

    results: dict[str, Any] = {"variants": {}, "invalid_labels": invalid, "label_names_missing_from_catalog": missing_names}
    rows_by: dict[str, list[dict[str, Any]]] = {}
    for name, config in variants().items():
        router = Router(graph, scorer.lexicon, config)
        rows_by[name] = [scorer.score_item(router, item) for item in scored_items]

    learned_specs = list(learned_urls or [])
    learned_routers: dict[str, Router] = {}
    if learned_specs:
        from ..learned import LearnedRouter

        for label, url in learned_specs:
            lrouter = LearnedRouter(graph, scorer.lexicon, url=url, fallback_to_lexical=False, cache=True)
            lrouter.warm_cache([item.text for item in items], label=label, progress=True)
            learned_routers[label] = lrouter
            rows_by[label] = [scorer.score_item(lrouter, item) for item in scored_items]

    # Two packs that ignore the request, built from the tools the vocabulary names outright.
    generic_nodes = scorer.generic_tools()
    generic_keys = {str(node.data.get("clone_of") or node.key) for node in generic_nodes}
    generic_chars = scorer.generic_block_chars()
    header_chars = len("\n".join(["[unrealcli]", HEADER_CANDIDATES, HEADER_CALL, LEGEND, ""]))
    rows_by[GENERIC_ONLY] = []
    rows_by[BM25_PLUS_GENERIC] = []
    for item, base in zip(scored_items, rows_by[BM25]):
        shared = {"id": item.id, "rank": None, "rank_with_fallback": None, "multi": item.multi_step, "silent": False}
        rows_by[GENERIC_ONLY].append({**shared, "pack_keys": generic_keys, "pack_chars": header_chars + generic_chars, "pack_tools": len(generic_nodes), **scorer.score_pack(item, generic_keys)})
        both = base["pack_keys"] | generic_keys
        rows_by[BM25_PLUS_GENERIC].append(
            {**shared, "pack_keys": both, "pack_chars": (base["pack_chars"] or header_chars) + generic_chars, "pack_tools": len(both), **scorer.score_pack(item, both)}
        )

    learned_names = [label for label, _url in learned_specs]
    order = [GENERIC_ONLY, BM25, BM25_PLUS_GENERIC] + [name for name in variants() if name != BM25] + learned_names
    for name in order:
        with_ci = name in (FULL, *BASELINES) or name in learned_names
        results["variants"][name] = aggregate(rows_by[name], samples if with_ci else 0, ranked=name not in (GENERIC_ONLY, BM25_PLUS_GENERIC))
    results["generic_tools"] = {"count": len(generic_nodes), "chars": generic_chars}

    full_rows = rows_by[FULL]
    results["comparisons"] = {
        f"{FULL} vs {baseline}": {key: compare(full_rows, rows_by[baseline], key) for key in ("pack_hit", "pack_complete")}
        for baseline in (BM25, BM25_PLUS_GENERIC)
    }
    for index, label in enumerate(learned_names):
        for baseline in (BM25, BM25_PLUS_GENERIC, FULL):
            results["comparisons"][f"{label} vs {baseline}"] = {
                key: compare(rows_by[label], rows_by[baseline], key) for key in ("pack_hit", "pack_first_choice", "pack_complete")
            }
        if index > 0:
            first_learned = learned_names[0]
            results["comparisons"][f"{label} vs {first_learned}"] = {
                key: compare(rows_by[label], rows_by[first_learned], key) for key in ("pack_hit", "pack_first_choice", "pack_complete")
            }

    # Held-out items whose text was seen during tuning are also scored on their own, so a
    # reader can check that they do not carry the result.
    clean = [index for index, item in enumerate(scored_items) if not item.exposed]
    if len(clean) < len(scored_items):
        results["without_exposed_items"] = {"exposed_scored_items": len(scored_items) - len(clean)}
        for name in (FULL, BM25, BM25_PLUS_GENERIC, *learned_names):
            results["without_exposed_items"][name] = aggregate(
                [rows_by[name][index] for index in clean],
                samples if (name == FULL or name in learned_names) else 0,
                ranked=name != BM25_PLUS_GENERIC,
            )

    # Strata: where the router helps and where it does not.
    strata_fns: list[tuple[str, Callable[[EvalItem], str]]] = [
        ("slice", lambda item: item.slice),
        ("asset_reference", lambda item: item.asset_reference),
        ("writer", lambda item: item.writer or "?"),
        ("lexical_overlap", lambda item: "low (<0.2)" if (o := scorer.lexical_overlap(item)) < 0.2 else ("mid (0.2-0.5)" if o < 0.5 else "high (>=0.5)")),
    ]

    def stratum(label: str, key: Callable[[EvalItem], str]) -> None:
        groups: dict[str, list[int]] = {}
        for index, item in enumerate(scored_items):
            groups.setdefault(key(item), []).append(index)
        table = {}
        for group, indexes in sorted(groups.items()):
            pick = lambda name: [rows_by[name][index] for index in indexes]  # noqa: E731
            table[group] = {
                "n": len(indexes),
                "pack_hit": round(_share(pick(FULL), "pack_hit"), 4),
                "pack_complete": round(_share(pick(FULL), "pack_complete"), 4),
                "bm25_pack_hit": round(_share(pick(BM25), "pack_hit"), 4),
                "bm25_generic_pack_hit": round(_share(pick(BM25_PLUS_GENERIC), "pack_hit"), 4),
                "bm25_generic_pack_complete": round(_share(pick(BM25_PLUS_GENERIC), "pack_complete"), 4),
                "full_recall@5": round(recall_at(pick(FULL), 5), 4),
                "bm25_recall@5": round(recall_at(pick(BM25), 5), 4),
            }
        results.setdefault("strata", {})[label] = table

    for label, fn in strata_fns:
        stratum(label, fn)
    results["lexical_overlap_mean"] = round(_mean([scorer.lexical_overlap(item) for item in scored_items]), 4)

    # Route-level behavior of the full pipeline on every request, scored or not.
    router = Router(graph, scorer.lexicon)
    routes, acting, no_native, latency = _evaluate_route_behavior(router, items, scored_items, full_rows)
    results["routes"] = routes
    results["acting_tools_on_read_requests"] = acting
    if no_native is not None:
        results["no_native_tool"] = no_native
    if latency is not None:
        results["latency_ms"] = latency

    by_id = {item.id: item for item in scored_items}
    results["failures"] = [
        {"id": row["id"], "text": by_id[row["id"]].text, "intent": row.get("intent"), "top": row.get("top_tool"), "gold": by_id[row["id"]].gold_any[:3], "rank": row["rank"]}
        for row in full_rows
        if not row.get("pack_hit")
    ]

    if learned_specs:
        results["learned"] = {}
        for label, url in learned_specs:
            lrows = rows_by[label]
            lroutes, lacting, lno_native, llatency = _evaluate_route_behavior(learned_routers[label], items, scored_items, lrows)
            lstrata: dict[str, dict[str, Any]] = {}
            for sname, sfn in strata_fns:
                groups: dict[str, list[int]] = {}
                for index, item in enumerate(scored_items):
                    groups.setdefault(sfn(item), []).append(index)
                lstrata[sname] = {}
                for group, indexes in sorted(groups.items()):
                    picked = [lrows[index] for index in indexes]
                    packed = [row for row in picked if row["pack_chars"]]
                    lstrata[sname][group] = {
                        "n": len(indexes),
                        "pack_hit": round(_share(picked, "pack_hit"), 4),
                        "pack_first_choice": round(_share(picked, "pack_first_choice"), 4),
                        "pack_complete": round(_share(picked, "pack_complete"), 4),
                        "recall@5": round(recall_at(picked, 5), 4),
                        "mrr": round(_mean([1.0 / row["rank"] if row["rank"] else 0.0 for row in picked]), 4),
                        "pack_chars_mean": round(_mean([float(row["pack_chars"]) for row in packed])),
                    }
            entry: dict[str, Any] = {
                "url": url,
                "routes": lroutes,
                "acting_tools_on_read_requests": lacting,
                "strata": lstrata,
                "failures": [
                    {"id": row["id"], "text": by_id[row["id"]].text, "intent": row.get("intent"), "top": row.get("top_tool"), "gold": by_id[row["id"]].gold_any[:3], "rank": row["rank"]}
                    for row in lrows
                    if not row.get("pack_hit")
                ],
            }
            if lno_native is not None:
                entry["no_native_tool"] = lno_native
            if llatency is not None:
                entry["latency_ms"] = llatency
            results["learned"][label] = entry
    return results


HOOK_LATENCY_PROMPT = "set the roughness on MI_Quinn_01 to 0.4"


def hook_latency(db_path: str, samples: int, prompt: str = HOOK_LATENCY_PROMPT) -> dict[str, Any]:
    """Wall time of the prompt hook as Claude Code runs it: a new Python process per prompt.

    Every sample is the first prompt of a new session, so the hook routes, renders and
    prints a pack each time. With one session id for all samples it would find everything
    already sent from the second run on and return before rendering anything. Session
    state goes to a temporary folder that is removed afterward. ``packs_emitted`` says how
    many of the runs printed a pack.
    """
    environment = dict(os.environ, UCLI_DB=db_path, PYTHONDONTWRITEBYTECODE="1")
    package_root = os.path.dirname(os.path.dirname(os.path.dirname(os.path.abspath(__file__))))
    environment["PYTHONPATH"] = package_root + os.pathsep + environment.get("PYTHONPATH", "")
    timings = []
    emitted = 0
    with tempfile.TemporaryDirectory(prefix="ucli_bench_hook_") as scratch:
        environment.update(TEMP=scratch, TMP=scratch, TMPDIR=scratch, XDG_CACHE_HOME=scratch)
        for index in range(max(0, samples)):
            payload = json.dumps({"hook_event_name": "UserPromptSubmit", "session_id": f"bench-latency-{os.getpid()}-{index}", "prompt": prompt})
            started = time.perf_counter()
            done = subprocess.run([sys.executable, "-m", "ucli", "hook"], input=payload.encode("utf-8"), stdout=subprocess.PIPE, stderr=subprocess.DEVNULL, env=environment, timeout=60, check=False)
            timings.append((time.perf_counter() - started) * 1000.0)
            emitted += int(bool(done.stdout.strip()))
    timings.sort()
    return {"samples": len(timings), "p50": round(timings[len(timings) // 2], 1), "max": round(timings[-1], 1), "packs_emitted": emitted} if timings else {}


def run_routing_command(args: argparse.Namespace) -> int:
    db_path = existing_db_path(args.db)
    graph = Graph(db_path, readonly=True)
    items = load_items(args.eval, args.split)
    if not items:
        raise SystemExit(f"no items in split {args.split!r} of {args.eval}")
    learned_specs = _parse_learned_specs(getattr(args, "learned_url", None), getattr(args, "learned_label", None))
    results = evaluate(graph, items, samples=args.bootstrap, learned_urls=learned_specs or None)
    failures = results.pop("failures")
    learned_failures: dict[str, list[dict[str, Any]]] = {}
    for label, entry in (results.get("learned") or {}).items():
        learned_failures[label] = entry.pop("failures", [])
    meta = {key: graph.get_meta(key) for key in ("engine_version", "catalog")}
    graph.close()
    if getattr(args, "hook_latency", 0):
        results["hook_latency_ms"] = hook_latency(db_path, args.hook_latency)
    results["meta"] = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "eval_file": args.eval.replace("\\", "/").rsplit("/", 1)[-1],
        "eval_hash": file_hash(args.eval),
        "split": args.split,
        "eval": summarize(items),
        **meta,
        "router_config": asdict(RouterConfig()),
        "produced_by": provenance(),
        "bootstrap_samples": args.bootstrap,
        "note": (
            "Retrieval metrics only (including learned HTTP router variants); task success was not measured."
            if learned_specs
            else "Retrieval metrics only. No model was called; task success was not measured."
        ),
    }
    if learned_specs:
        results["meta"]["learned_urls"] = [{"label": label, "url": url} for label, url in learned_specs]

    variants_table = results["variants"]
    print(f"eval {results['meta']['eval_file']} [{args.split}] hash {results['meta']['eval_hash']}: {len(items)} requests, "
          f"{variants_table[BM25]['n']} scored for retrieval, {len(results['invalid_labels'])} with labels not in this catalog")
    print(f"{'variant':50} {'hit':>6} {'first':>6} {'compl.':>6} {'R@1':>6} {'R@5':>6} {'MRR':>6} {'chars':>7} {'tools':>6}")

    def cell(value: float | None) -> str:
        return f"{value:6.3f}" if value is not None else f"{'-':>6}"

    for name, row in variants_table.items():
        print(f"{name:50} {cell(row['pack_hit'])} {cell(row['pack_first_choice'])} {cell(row['pack_complete'])} {cell(row['recall@1'])} {cell(row['recall@5'])} {cell(row['mrr'])} "
              f"{row['pack_chars_mean']:7,} {row['pack_tools_mean']:6.2f}")
    full = variants_table[FULL]
    if full["pack_hit_ci95"]:
        print(f"full: pack hit {full['pack_hit']:.3f} (95% CI {full['pack_hit_ci95'][0]:.3f}-{full['pack_hit_ci95'][1]:.3f}), "
              f"complete {full['pack_complete']:.3f} ({full['pack_complete_ci95'][0]:.3f}-{full['pack_complete_ci95'][1]:.3f}), multi-step complete {full['pack_complete_multi']}")
    for label, _url in learned_specs:
        lrow = variants_table[label]
        if lrow["pack_hit_ci95"]:
            print(f"{label}: pack hit {lrow['pack_hit']:.3f} (95% CI {lrow['pack_hit_ci95'][0]:.3f}-{lrow['pack_hit_ci95'][1]:.3f}), "
                  f"complete {lrow['pack_complete']:.3f} ({lrow['pack_complete_ci95'][0]:.3f}-{lrow['pack_complete_ci95'][1]:.3f}), multi-step complete {lrow['pack_complete_multi']}")
    for label, table in results["comparisons"].items():
        print(f"{label}: " + "; ".join(f"{key} +{value['gained']}/-{value['lost']} (p={value['mcnemar_p']:.2g})" for key, value in table.items()))
    clean = results.get("without_exposed_items")
    if clean:
        row = clean[FULL]
        print(f"without the {clean['exposed_scored_items']} items whose text was seen during tuning (n={row['n']}): pack hit {row['pack_hit']:.3f}, complete {row['pack_complete']:.3f}; "
              f"bm25 + generic {clean[BM25_PLUS_GENERIC]['pack_hit']:.3f} / {clean[BM25_PLUS_GENERIC]['pack_complete']:.3f}")
    for label, table in results.get("strata", {}).items():
        print(f"by {label}:")
        for group, row in table.items():
            print(f"  {group:22} n={row['n']:3}  hit {row['pack_hit']:.3f}  complete {row['pack_complete']:.3f}  | bm25 hit {row['bm25_pack_hit']:.3f}  bm25+generic hit {row['bm25_generic_pack_hit']:.3f} complete {row['bm25_generic_pack_complete']:.3f}")
    print("routes:", json.dumps(results["routes"]))
    print("acting tools on read requests:", json.dumps(results["acting_tools_on_read_requests"]), "| latency:", json.dumps(results.get("latency_ms")), "| hook:", json.dumps(results.get("hook_latency_ms")))
    for label, entry in (results.get("learned") or {}).items():
        print(f"[{label}] routes:", json.dumps(entry["routes"]))
        print(f"[{label}] acting tools on read requests:", json.dumps(entry["acting_tools_on_read_requests"]), "| no_native_tool:", json.dumps(entry.get("no_native_tool")), "| latency:", json.dumps(entry.get("latency_ms")))
    if args.failures:
        if args.split != "dev":
            print("(misses are only listed for the dev split, so the test split stays unseen)")
        else:
            for failure in failures[: args.failures]:
                print(f"  MISS {failure['id']} [{failure['intent']}] {failure['text'][:110]!r}\n       top={failure['top']}  gold={failure['gold']}  rank={failure['rank']}")
            for label, lfails in learned_failures.items():
                for failure in lfails[: args.failures]:
                    print(f"  MISS[{label}] {failure['id']} [{failure['intent']}] {failure['text'][:110]!r}\n       top={failure['top']}  gold={failure['gold']}  rank={failure['rank']}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(results, handle, indent=1)
        print(f"wrote {args.out}")
    return 0
