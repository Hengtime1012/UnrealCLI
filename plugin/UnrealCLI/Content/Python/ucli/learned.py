"""Learned router client: stdlib HTTP client + verified compact-signature pack assembly.

Talks to a local model server (``UCLI_MODEL_URL``, default ``http://127.0.0.1:8765/route``)
using Python's standard library only (``urllib.request``, zero third-party dependencies,
no ``import unreal``).

Pipeline:
1. Run UnrealCLI's deterministic ``DecisionEngine`` + SQLite ``Graph`` to ground named
   assets/classes, superclasses, operations, graph-answerability, and a top-25 hybrid
   BM25/graph shortlist (plus sibling rosters of the top matched toolsets and a static
   ``ucli map`` fingerprint).
2. POST that structured JSON payload to the model endpoint and receive
   ``{"route": "tools" | "graph" | "none", "tools": ["Toolset.Tool", ...]}``.
3. Verify every returned tool name against the SQLite catalog (never inventing tools),
   handle ``graph`` lookups via ``ucli.answers.answer_lookup``, handle ``none`` abstention,
   and assemble the verified compact-signature context pack via ``ucli.pack.build_pack``
   and ``ucli.signature``.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import sys
import time
import urllib.error
import urllib.parse
import urllib.request
from typing import Any

from .answers import answer_lookup
from .decision import ROUTE_DIRECT, ROUTE_GRAPH, ROUTE_PACK, Decision
from .graph import query
from .graph.store import Graph, Node
from .lexicon import Lexicon
from .pack import build_pack as render_pack
from .router import RankedTool, RouteResult, Router, RouterConfig
from .text import printable
from .tokens import TokenCounter

DEFAULT_MODEL_URL = "http://127.0.0.1:8765/route"
DEFAULT_TIMEOUT_S = 120.0
DEFAULT_SHORTLIST_LIMIT = 25
DEFAULT_ROSTER_TOOLSETS = 5
DEFAULT_ROSTER_MAX_TOOLS = 80
DEFAULT_MAX_TOOLS = 10
PROTOCOL_VERSION = 1

_ROUTE_ALIASES = {
    "tools": "tools",
    "tool": "tools",
    "pack": "tools",
    "pack+discovery": "tools",
    "graph": "graph",
    "lookup": "graph",
    "none": "none",
    "direct": "none",
    "abstain": "none",
    "silent": "none",
}


class LearnedRouterError(RuntimeError):
    """Raised when the learned router HTTP endpoint cannot be reached or returns bad JSON."""


def default_model_url(explicit: str | None = None) -> str:
    """Resolve the learned router endpoint URL from explicit arg or environment."""
    if explicit:
        return explicit
    return os.environ.get("UCLI_MODEL_URL") or os.environ.get("UCLI_LEARNED_URL") or DEFAULT_MODEL_URL


def _first_sentence(text: str, limit: int = 120) -> str:
    text = " ".join((text or "").split())
    for stop in (". ", "\n"):
        if stop in text:
            text = text.split(stop, 1)[0] + "."
            break
    if len(text) <= limit:
        return text
    return text[:limit].rsplit(" ", 1)[0].rstrip(",;:") + "..."


def catalog_map_ref(graph: Graph) -> dict[str, Any]:
    """Deterministic fingerprint of the indexed tool catalog (matches ``ucli map``)."""
    lines: list[str] = []
    toolset_count = 0
    tool_count = 0
    for toolset in graph.nodes("toolset"):
        toolset_count += 1
        tool_ids = [target for _kind, target, _weight in graph.out_edges(toolset.id, ["has_tool"])]
        names = sorted(node.name for node in graph.nodes_by_ids(tool_ids).values())
        tool_count += len(names)
        lines.append(f"{toolset.key}: {', '.join(names)}")
    digest = hashlib.sha256("\n".join(lines).encode("utf-8")).hexdigest()[:16]
    return {"catalog_hash": digest, "toolsets": toolset_count, "tools": tool_count}


def _tool_edge_names(graph: Graph, node_id: int, kinds: tuple[str, ...], limit: int) -> list[str]:
    targets = [dst for _kind, dst, _w in graph.out_edges(node_id, kinds)]
    if not targets:
        return []
    nodes = graph.nodes_by_ids(targets)
    names = sorted({nodes[tid].key for tid in targets if tid in nodes})
    return names[:limit]


def _entity_payload(graph: Graph, decision: Decision) -> list[dict[str, Any]]:
    out: list[dict[str, Any]] = []
    for entity in decision.entities:
        superclasses: list[str] = []
        generated: list[str] = []
        if entity.resolved:
            asset = graph.node("asset", entity.resolved[0])
            if asset is not None:
                for cls_name, _depth, how in query.asset_class_chain(graph, asset):
                    if cls_name in query.GENERIC_CLASSES:
                        continue
                    target = superclasses if how == "is" else generated
                    if cls_name not in target and len(target) < 4:
                        target.append(cls_name)
        elif entity.class_hint:
            for cls_name, _depth in query.class_ancestors(graph, entity.class_hint):
                if cls_name not in query.GENERIC_CLASSES and cls_name not in superclasses and len(superclasses) < 4:
                    superclasses.append(cls_name)
        out.append(
            {
                "text": entity.text,
                "kind": entity.kind,
                "class": entity.class_hint,
                "resolved": list(entity.resolved[:3]),
                "superclasses": superclasses,
                "generated_classes": generated,
                "exact": entity.exact,
                "target": entity.target,
                "stale": entity.stale,
            }
        )
    return out


def build_shortlist(
    graph: Graph,
    router: Router,
    decision: Decision,
    limit: int = DEFAULT_SHORTLIST_LIMIT,
) -> list[RankedTool]:
    """Deterministic top-K hybrid BM25 + graph shortlist for the learned router.

    Combines operation first-steps, standard ranking, clause-split ranking (for multi-step
    requests), read-before-write inspector, handle-producing companions, and generic tools,
    deduplicated by clone group.
    """
    seen_clones: set[str] = set()
    merged: list[RankedTool] = []

    def push(tool: RankedTool) -> None:
        clone = str(tool.node.data.get("clone_of") or tool.node.key)
        if clone not in seen_clones:
            seen_clones.add(clone)
            merged.append(tool)

    lead = router._operation_tools(decision, set())
    for tool in lead:
        push(tool)

    base_ranking = router.rank(decision, limit=max(40, limit * 2))
    clause_ranking: list[RankedTool] = []
    clauses = router.engine.split_clauses(decision.request)
    if len(clauses) >= 2 and decision.intent not in ("lookup", "conceptual"):
        clause_router = Router(graph, router.lexicon, RouterConfig(use_clauses=True), router.counter)
        clause_ranking = clause_router.rank_request(decision, limit=max(40, limit * 2))

    # Interleave base and clause-split rankings so multi-step clauses surface early.
    max_len = max(len(base_ranking), len(clause_ranking))
    for index in range(max_len):
        if index < len(base_ranking):
            push(base_ranking[index])
        if index < len(clause_ranking):
            push(clause_ranking[index])
        if len(merged) >= max(limit + 8, 32):
            break

    # Surface read-before-write inspector and handle companions for the top candidates.
    top_window = merged[: max(1, min(6, len(merged)))]
    if top_window and decision.access == "write":
        have_ids = {tool.node.id for tool in merged}
        inspector = router._inspector(top_window[0], have_ids)
        if inspector is not None:
            push(inspector)
    for companion in router._companions(top_window, base_ranking):
        push(companion)
    for generic in router._generic_tools(decision, merged):
        push(generic)

    return merged[:limit]


def _toolset_rosters(
    graph: Graph,
    shortlist: list[RankedTool],
    max_toolsets: int = DEFAULT_ROSTER_TOOLSETS,
    max_tools_per_toolset: int = DEFAULT_ROSTER_MAX_TOOLS,
) -> dict[str, list[str]]:
    """Compact name-only tool lists for the top matched toolsets."""
    toolsets: list[str] = []
    shortlist_by_ts: dict[str, list[str]] = {}
    for tool in shortlist:
        ts_name = str(tool.node.data.get("toolset") or "")
        if not ts_name:
            continue
        short_name = str(tool.node.data.get("short") or tool.node.name)
        shortlist_by_ts.setdefault(ts_name, []).append(short_name)
        if ts_name not in toolsets and len(toolsets) < max_toolsets:
            toolsets.append(ts_name)

    rosters: dict[str, list[str]] = {}
    for ts_name in toolsets:
        ts_node = graph.node("toolset", ts_name)
        if ts_node is None:
            continue
        tool_ids = [dst for _kind, dst, _w in graph.out_edges(ts_node.id, ["has_tool"])]
        names = sorted(str(node.data.get("short") or node.name) for node in graph.nodes_by_ids(tool_ids).values())
        if len(names) > max_tools_per_toolset:
            # Keep every shortlisted tool from this toolset first, then fill evenly across the rest.
            pinned = list(dict.fromkeys(shortlist_by_ts.get(ts_name, [])))
            pinned_set = set(pinned)
            rest = [name for name in names if name not in pinned_set]
            room = max(0, max_tools_per_toolset - len(pinned))
            if room and len(rest) > room:
                step = len(rest) / room
                sampled = [rest[int(i * step)] for i in range(room)]
                names = sorted(set(pinned) | set(sampled))
            else:
                names = sorted(set(pinned) | set(rest[:room]))
        rosters[ts_name] = names
    return rosters


def build_route_payload(
    graph: Graph,
    router: Router,
    request: str,
    *,
    decision: Decision | None = None,
    shortlist: list[RankedTool] | None = None,
    shortlist_limit: int = DEFAULT_SHORTLIST_LIMIT,
    roster_toolsets: int = DEFAULT_ROSTER_TOOLSETS,
    max_tools: int = DEFAULT_MAX_TOOLS,
    map_ref: dict[str, Any] | None = None,
) -> tuple[dict[str, Any], Decision, list[RankedTool]]:
    """Build the JSON request payload sent to the learned router endpoint.

    Returns ``(payload_dict, decision, shortlist_ranked_tools)``. Exported so training-data
    generators and reward evaluators construct the exact same input as runtime inference.
    """
    decision = decision if decision is not None else router.engine.decide(request)
    shortlist = shortlist if shortlist is not None else build_shortlist(graph, router, decision, limit=shortlist_limit)
    graph_answer = answer_lookup(graph, router.lexicon, decision) if decision.intent == "lookup" else None

    shortlist_items: list[dict[str, Any]] = []
    for tool in shortlist:
        data = tool.node.data
        shortlist_items.append(
            {
                "name": tool.node.key,
                "short": printable(str(data.get("short") or tool.node.name)),
                "toolset": printable(str(data.get("toolset") or "")),
                "access": str(data.get("access") or ""),
                "summary": _first_sentence(str(data.get("description") or ""), 120),
                "takes": _tool_edge_names(graph, tool.node.id, ("takes", "takes_class"), 4),
                "returns": _tool_edge_names(graph, tool.node.id, ("returns",), 3),
                "role": tool.role,
                "score": round(float(tool.score), 3),
            }
        )

    payload: dict[str, Any] = {
        "version": PROTOCOL_VERSION,
        "request": decision.request,
        "decision": {
            "intent": decision.intent,
            "confidence": round(decision.confidence, 2),
            "access": decision.access,
            "verb": decision.verb,
            "domains": {name: round(score, 2) for name, score in sorted(decision.domains.items(), key=lambda item: -item[1])[:4]},
            "operations": list(decision.operations),
            "kinds": list(decision.kinds),
            "grounded": decision.grounded,
            "negated": decision.negated,
            "graph_answerable": graph_answer is not None,
            "graph_answer_kind": graph_answer.kind if graph_answer is not None else "",
            "entities": _entity_payload(graph, decision),
        },
        "shortlist": shortlist_items,
        "toolset_rosters": _toolset_rosters(graph, shortlist, max_toolsets=roster_toolsets),
        "map_ref": map_ref if map_ref is not None else catalog_map_ref(graph),
        "max_tools": max_tools,
    }
    return payload, decision, shortlist


def resolve_tool_nodes(
    graph: Graph,
    raw_names: list[Any],
    shortlist: list[RankedTool] | None = None,
    rosters: dict[str, list[str]] | None = None,
) -> list[Node]:
    """Verify model-selected tool names against the SQLite graph; never invent tools.

    Accepts exact ``Toolset.Tool`` keys, falls back to unambiguous short-name matches in
    the shortlist, active toolset rosters, or the catalog. Deduplicates by clone group while
    preserving the model's priority order.
    """
    shortlist_by_short: dict[str, list[Node]] = {}
    shortlist_lower: dict[str, Node] = {}
    for item in shortlist or ():
        short_key = str(item.node.data.get("short") or item.node.name).lower()
        shortlist_by_short.setdefault(short_key, []).append(item.node)
        shortlist_lower[item.node.key.lower()] = item.node

    verified: list[Node] = []
    seen_clones: set[str] = set()

    def accept(node: Node | None) -> bool:
        if node is None or node.kind != "tool":
            return False
        clone = str(node.data.get("clone_of") or node.key)
        if clone in seen_clones:
            return False
        seen_clones.add(clone)
        verified.append(node)
        return True

    for item in raw_names:
        if not isinstance(item, str):
            continue
        cleaned = item.strip().strip("`\"' ")
        if not cleaned:
            continue
        node = graph.node("tool", cleaned)
        if accept(node):
            continue
        if cleaned.lower() in shortlist_lower:
            if accept(shortlist_lower[cleaned.lower()]):
                continue
        # Try expanding Toolset + short name from active rosters if model emitted a short name.
        if "." not in cleaned:
            low = cleaned.lower()
            if len(shortlist_by_short.get(low, ())) == 1:
                if accept(shortlist_by_short[low][0]):
                    continue
            roster_hits: list[Node] = []
            for ts_name, names in (rosters or {}).items():
                for candidate in names:
                    if candidate.lower() == low:
                        hit = graph.node("tool", f"{ts_name}.{candidate}")
                        if hit is not None:
                            roster_hits.append(hit)
            if len(roster_hits) == 1:
                if accept(roster_hits[0]):
                    continue
            catalog_hits = graph.find_by_name("tool", cleaned)
            if len(catalog_hits) == 1:
                accept(catalog_hits[0])
                continue
        else:
            # Case-insensitive full-key match, then unique 2-segment Toolset.Tool suffix, then unique short name.
            short = cleaned.rsplit(".", 1)[-1]
            candidates = graph.find_by_name("tool", short)
            exact_ci = [hit for hit in candidates if hit.key.lower() == cleaned.lower()]
            if exact_ci:
                accept(exact_ci[0])
                continue
            parts = cleaned.split(".")
            if len(parts) >= 2:
                suffix = "." + ".".join(parts[-2:]).lower()
                suffix_hits = [hit for hit in candidates if hit.key.lower().endswith(suffix)]
                if len(suffix_hits) == 1:
                    accept(suffix_hits[0])
                    continue
            low_short = short.lower()
            if len(shortlist_by_short.get(low_short, ())) == 1:
                accept(shortlist_by_short[low_short][0])
                continue
            if len(candidates) == 1:
                accept(candidates[0])
                continue
    return verified


_TRUNC_ROUTE_RE = re.compile(r'"route"\s*:\s*"(tools|graph|none)"', re.IGNORECASE)
_TRUNC_TOOLS_START_RE = re.compile(r'"tools"\s*:\s*\[', re.IGNORECASE)
_QUOTED_TOOL_RE = re.compile(r'"([A-Za-z0-9_]+(?:\.[A-Za-z0-9_]+)+)"')


def _recover_truncated_response(response: dict[str, Any]) -> tuple[str, list[Any]]:
    """Recover route and complete tool identifiers when a long multi-step JSON output hit max_new_tokens."""
    route_kind = _normalize_route(response.get("route"))
    raw_tools = response.get("tools")
    tool_list: list[Any] = list(raw_tools) if isinstance(raw_tools, list) else []
    raw_text = response.get("raw_text")
    if (
        isinstance(raw_text, str)
        and raw_text
        and not tool_list
        and (response.get("format_ok") is False or response.get("finish_reason") == "length")
    ):
        rm = _TRUNC_ROUTE_RE.search(raw_text)
        if rm:
            recovered_route = _normalize_route(rm.group(1))
            if recovered_route in ("tools", "graph"):
                tm = _TRUNC_TOOLS_START_RE.search(raw_text)
                if tm:
                    extracted = _QUOTED_TOOL_RE.findall(raw_text[tm.end() :])
                    if extracted:
                        return recovered_route, extracted
    return route_kind, tool_list


def _normalize_route(raw: Any) -> str:
    if not isinstance(raw, str):
        return "tools"
    return _ROUTE_ALIASES.get(raw.strip().lower(), "tools")


def _build_ranking(verified_nodes: list[Node], shortlist: list[RankedTool], limit: int = 50) -> list[RankedTool]:
    """Order model-selected tools first, followed by remaining shortlist tail for Recall@K."""
    ranked: list[RankedTool] = []
    seen_clones: set[str] = set()
    for index, node in enumerate(verified_nodes):
        clone = str(node.data.get("clone_of") or node.key)
        if clone in seen_clones:
            continue
        seen_clones.add(clone)
        ranked.append(RankedTool(node, round(max(0.5, 2.0 - 0.05 * index), 3), "primary", ["learned router"]))
    for tool in shortlist:
        clone = str(tool.node.data.get("clone_of") or tool.node.key)
        if clone in seen_clones:
            continue
        seen_clones.add(clone)
        ranked.append(RankedTool(tool.node, round(min(0.45, tool.score * 0.1), 3), tool.role, tool.why))
        if len(ranked) >= limit:
            break
    return ranked[:limit]


def assemble_learned_result(
    graph: Graph,
    router: Router,
    decision: Decision,
    response: dict[str, Any],
    shortlist: list[RankedTool],
    *,
    rosters: dict[str, list[str]] | None = None,
    k: int | None = None,
    token_budget: int | None = None,
    build_pack: bool = True,
    elapsed_ms: float = 0.0,
    augment_graph: bool = True,
) -> RouteResult:
    """Turn a parsed model JSON response into a verified ``RouteResult`` and compact pack.

    Uses ``ucli.pack.build_pack`` and ``ucli.signature`` so every emitted signature obeys
    UnrealCLI's round-trip-verified compact notation. When ``augment_graph`` is enabled,
    attaches deterministic, read-safe knowledge-graph companions (situational first-step
    readers, read-before-write inspectors, ``returns->takes`` handle producers, and
    access-matched generic fallback tools) without ever adding write tools to read requests.
    """
    route_kind, tool_list = _recover_truncated_response(response)
    verified = resolve_tool_nodes(graph, tool_list, shortlist=shortlist, rosters=rosters)

    result = RouteResult(decision=decision)
    result.ranking = _build_ranking(verified, shortlist)
    result.retrieval_confidence = 0.9 if verified else (1.0 if route_kind == "none" else 0.0)
    reason = response.get("reason")
    if isinstance(reason, str) and reason.strip():
        decision.reasons.append(f"learned: {reason.strip()[:160]}")

    if route_kind == "none":
        decision.route = ROUTE_DIRECT
        result.abstain = True
        result.tools = []
        result.ranking = []
        result.elapsed_ms = elapsed_ms
        return result

    if route_kind == "graph":
        answer = answer_lookup(graph, router.lexicon, decision)
        if answer is not None:
            decision.route = ROUTE_GRAPH
            result.answer = answer
            live = [
                RankedTool(node, round(max(0.1, 1.0 - 0.05 * i), 3), "context", ["learned router (live check)"])
                for i, node in enumerate(verified[:4])
            ]
            if not live:
                live = router._operation_tools(decision, set())
            result.tools = live
            if build_pack:
                budget = token_budget if token_budget is not None else decision.token_budget
                result.pack, result.tools = render_pack(
                    graph, result, budget, router.counter, schema_mode=router.schema_mode, max_chars=router.max_pack_chars
                )
                result.pack_tokens = router.counter.count(result.pack)
            result.elapsed_ms = elapsed_ms
            return result
        decision.reasons.append("learned selected graph, but no deterministic graph query matched: using tools")

    # route_kind == "tools" (or graph fallback when answer_lookup returned None)
    read_only = decision.access == "read"
    if not verified:
        if not augment_graph or not shortlist:
            result.abstain = True
            result.tools = []
            result.elapsed_ms = elapsed_ms
            return result
        # Model asked for tools, but none resolved in the catalog: fall back to access-safe shortlist.
        fallback_pool = [
            tool.node for tool in shortlist
            if not read_only or tool.node.data.get("access") == "read"
        ]
        if not fallback_pool:
            fallback_pool = [tool.node for tool in shortlist]
        verified = fallback_pool[: max(4, min(6, decision.k or 5))]
        result.ranking = _build_ranking(verified, shortlist)
        decision.reasons.append("learned returned no catalog-verified tools: fell back to shortlist")

    max_keep = k if k is not None else max(DEFAULT_MAX_TOOLS, decision.k)
    chosen_nodes = verified[:max_keep]
    fallback_set = set(router.lexicon.fallback_tools)
    explicit_python = "python" in decision.operations
    all_fallback = all(node.key in fallback_set for node in chosen_nodes)

    chosen: list[RankedTool] = []
    have_clones: set[str] = set()
    have_ids: set[int] = set()
    for index, node in enumerate(chosen_nodes):
        clone = str(node.data.get("clone_of") or node.key)
        if clone in have_clones:
            continue
        have_clones.add(clone)
        have_ids.add(node.id)
        is_fallback = node.key in fallback_set and not explicit_python and (index > 0 or all_fallback)
        role = "fallback" if is_fallback else "primary"
        chosen.append(RankedTool(node, round(max(0.05, 1.0 - 0.05 * index), 3), role, ["learned router"]))

    if augment_graph and chosen:
        # 1. Situational read-only first steps ("the mesh I have open", "selected actors", "current level")
        situational_ops = [op for op in decision.operations if op in ("open_asset", "selection", "current_level")]
        if situational_ops:
            lead_ops: list[RankedTool] = []
            for op_name in situational_ops:
                operation = router.lexicon.operations.get(op_name)
                for tool_name in (operation.tools[:1] if operation else ()):
                    node = graph.node("tool", tool_name)
                    if node is None or node.data.get("access") != "read":
                        continue
                    clone = str(node.data.get("clone_of") or node.key)
                    if clone not in have_clones:
                        have_clones.add(clone)
                        have_ids.add(node.id)
                        lead_ops.append(RankedTool(node, 0.96, "context", [operation.why or op_name]))
            if lead_ops:
                # Keep model's #1 pick at index 0 for R@1/MRR while ensuring first-step reader is in the pack.
                chosen = [chosen[0]] + lead_ops + chosen[1:]

        # 2. Read-before-write overview inspector for write/execute primary tool (strictly read-only)
        if not read_only and chosen[0].node.data.get("access") in ("write", "execute"):
            inspector = router._inspector(chosen[0], have_ids)
            if inspector is not None:
                clone = str(inspector.node.data.get("clone_of") or inspector.node.key)
                if clone not in have_clones:
                    have_clones.add(clone)
                    have_ids.add(inspector.node.id)
                    chosen.insert(1, inspector)

        # 3. Handle-producing companions (returns->takes and mentions edges; strictly read-filtered on read requests)
        for comp in router._companions(chosen[:3], shortlist)[:2]:
            if read_only and comp.node.data.get("access") in ("write", "execute"):
                continue
            clone = str(comp.node.data.get("clone_of") or comp.node.key)
            if clone not in have_clones:
                have_clones.add(clone)
                have_ids.add(comp.node.id)
                chosen.append(comp)

        # 4. Access-matched generic property fallback tools (read-only gets GetProperties only -> 0% write leakage)
        effective_read = read_only or all(t.node.data.get("access") == "read" for t in chosen if t.role == "primary")
        generic_names = router.lexicon.generic_tools.get("read" if effective_read else "write", [])
        for name in generic_names:
            node = graph.node("tool", name)
            if node is None:
                continue
            if effective_read and node.data.get("access") in ("write", "execute"):
                continue
            clone = str(node.data.get("clone_of") or node.key)
            if clone not in have_clones:
                have_clones.add(clone)
                have_ids.add(node.id)
                chosen.append(RankedTool(node, 0.0, "fallback", ["generic: reads or sets properties on any object"]))

    if decision.route in (ROUTE_DIRECT, ROUTE_GRAPH):
        decision.route = ROUTE_PACK
    result.abstain = False
    result.tools = chosen
    result.ranking = _build_ranking([t.node for t in chosen], shortlist)

    if decision.intent in ("build", "debug"):
        from .graph.build import SCOPE_SKILL

        hits = graph.search(SCOPE_SKILL, router._query_terms(decision), limit=2)
        skills = graph.nodes_by_ids(node_id for node_id, score in hits if score >= 6.0)
        result.skills = [skills[node_id] for node_id, _score in hits if node_id in skills]

    if build_pack:
        if token_budget is not None:
            budget = token_budget
        else:
            base_budget = max(decision.token_budget, 1600)
            budget = max(base_budget, 2600) if len(chosen) >= 6 else base_budget
        result.pack, result.tools = render_pack(
            graph, result, budget, router.counter, schema_mode=router.schema_mode, max_chars=router.max_pack_chars
        )
        result.pack_tokens = router.counter.count(result.pack)
    result.elapsed_ms = elapsed_ms
    return result


def post_route_request(url: str, payload: dict[str, Any], timeout: float = DEFAULT_TIMEOUT_S) -> dict[str, Any]:
    """POST ``payload`` as JSON to ``url`` using stdlib ``urllib.request`` and parse JSON reply."""
    body = json.dumps(payload, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    req = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            raw = resp.read().decode("utf-8", errors="replace")
    except urllib.error.HTTPError as error:
        detail = ""
        try:
            detail = error.read().decode("utf-8", errors="replace")[:200]
        except Exception:  # noqa: BLE001
            pass
        raise LearnedRouterError(f"HTTP {error.code} from {url}: {detail}") from error
    except (urllib.error.URLError, TimeoutError, OSError) as error:
        raise LearnedRouterError(f"cannot reach learned router at {url}: {error}") from error

    try:
        parsed = json.loads(raw)
    except json.JSONDecodeError as error:
        raise LearnedRouterError(f"invalid JSON from {url}: {error}") from error
    if not isinstance(parsed, dict):
        raise LearnedRouterError(f"expected JSON object from {url}, got {type(parsed).__name__}")
    return parsed


class LearnedRouter(Router):
    """Drop-in ``Router`` subclass backed by a local HTTP learned router endpoint."""

    def __init__(
        self,
        graph: Graph,
        lexicon: Lexicon | None = None,
        config: RouterConfig | None = None,
        counter: TokenCounter | None = None,
        *,
        url: str | None = None,
        timeout: float | None = None,
        shortlist_limit: int = DEFAULT_SHORTLIST_LIMIT,
        roster_toolsets: int = DEFAULT_ROSTER_TOOLSETS,
        max_tools: int = DEFAULT_MAX_TOOLS,
        fallback_to_lexical: bool = True,
        cache: bool = False,
    ) -> None:
        super().__init__(graph, lexicon=lexicon, config=config, counter=counter)
        self.url = default_model_url(url)
        env_timeout = os.environ.get("UCLI_MODEL_TIMEOUT")
        self.timeout = float(timeout if timeout is not None else (env_timeout or DEFAULT_TIMEOUT_S))
        self.shortlist_limit = shortlist_limit
        self.roster_toolsets = roster_toolsets
        self.max_tools = max_tools
        self.fallback_to_lexical = fallback_to_lexical
        self.cache_enabled = cache
        self._map_ref: dict[str, Any] | None = None
        self._cache: dict[str, tuple[dict[str, Any], list[RankedTool], dict[str, list[str]], float]] = {}

    def _get_map_ref(self) -> dict[str, Any]:
        if self._map_ref is None:
            self._map_ref = catalog_map_ref(self.graph)
        return self._map_ref

    def _query_model(
        self,
        request: str,
        decision: Decision | None = None,
    ) -> tuple[Decision, dict[str, Any], list[RankedTool], dict[str, list[str]], float]:
        decision = decision if decision is not None else self.engine.decide(request)
        cache_key = decision.request
        if self.cache_enabled and cache_key in self._cache:
            response, shortlist, rosters, elapsed_ms = self._cache[cache_key]
            return decision, response, shortlist, rosters, elapsed_ms

        started = time.perf_counter()
        payload, decision, shortlist = build_route_payload(
            self.graph,
            self,
            decision.request,
            decision=decision,
            shortlist_limit=self.shortlist_limit,
            roster_toolsets=self.roster_toolsets,
            max_tools=self.max_tools,
            map_ref=self._get_map_ref(),
        )
        response = post_route_request(self.url, payload, timeout=self.timeout)
        elapsed_ms = (time.perf_counter() - started) * 1000.0
        rosters = payload["toolset_rosters"]
        if self.cache_enabled:
            self._cache[cache_key] = (response, shortlist, rosters, elapsed_ms)
        return decision, response, shortlist, rosters, elapsed_ms

    def _batch_url(self) -> str:
        parsed = urllib.parse.urlsplit(self.url)
        path = parsed.path or "/route"
        if path.endswith("/route_batch"):
            batch_path = path
        elif path.endswith("/route"):
            batch_path = path[:-len("/route")] + "/route_batch"
        else:
            batch_path = path.rstrip("/") + "_batch"
        return urllib.parse.urlunsplit((parsed.scheme, parsed.netloc, batch_path, parsed.query, parsed.fragment))

    def warm_cache(
        self,
        requests: list[str],
        *,
        batch_size: int | None = None,
        label: str = "",
        progress: bool = False,
    ) -> int:
        """Pre-populate the per-request cache via ``POST /route_batch`` (falls back to ``/route`` on 404/405)."""
        if not self.cache_enabled or not requests:
            return 0
        pending: list[tuple[str, dict[str, Any], list[RankedTool], dict[str, list[str]]]] = []
        seen: set[str] = set()
        for raw_req in requests:
            decision = self.engine.decide(raw_req)
            key = decision.request
            if key in self._cache or key in seen:
                continue
            seen.add(key)
            payload, decision, shortlist = build_route_payload(
                self.graph,
                self,
                key,
                decision=decision,
                shortlist_limit=self.shortlist_limit,
                roster_toolsets=self.roster_toolsets,
                max_tools=self.max_tools,
                map_ref=self._get_map_ref(),
            )
            pending.append((key, payload, shortlist, payload["toolset_rosters"]))
        if not pending:
            return 0

        env_bs = os.environ.get("UCLI_BATCH_SIZE")
        bs = max(1, int(batch_size if batch_size is not None else (env_bs or 8)))
        batch_url = self._batch_url()
        use_batch = bs > 1
        started_all = time.perf_counter()
        completed = 0
        total = len(pending)

        index = 0
        while index < total:
            if use_batch:
                chunk = pending[index : index + bs]
                t0 = time.perf_counter()
                try:
                    reply = post_route_request(
                        batch_url,
                        {"payloads": [item[1] for item in chunk]},
                        timeout=max(self.timeout, self.timeout * 2.0),
                    )
                    items_out = reply.get("results")
                    if not isinstance(items_out, list) or len(items_out) != len(chunk):
                        raise LearnedRouterError(f"bad /route_batch response shape from {batch_url}")
                    chunk_ms = (time.perf_counter() - t0) * 1000.0
                    per_item_default = chunk_ms / max(1, len(chunk))
                    for (key, _payload, shortlist, rosters), resp in zip(chunk, items_out):
                        lat = float(resp.get("latency_ms") or per_item_default) if isinstance(resp, dict) else per_item_default
                        self._cache[key] = (resp if isinstance(resp, dict) else {}, shortlist, rosters, lat)
                    index += len(chunk)
                    completed += len(chunk)
                    if progress:
                        print(f"[learned] {label or self.url}: {completed}/{total} ({time.perf_counter() - started_all:.1f}s)", file=sys.stderr, flush=True)
                    continue
                except LearnedRouterError as error:
                    if "HTTP 404" in str(error) or "HTTP 405" in str(error):
                        use_batch = False
                    else:
                        raise
            key, payload, shortlist, rosters = pending[index]
            t0 = time.perf_counter()
            resp = post_route_request(self.url, payload, timeout=self.timeout)
            elapsed_ms = (time.perf_counter() - t0) * 1000.0
            self._cache[key] = (resp, shortlist, rosters, elapsed_ms)
            index += 1
            completed += 1
            if progress and (completed % 10 == 0 or completed == total):
                print(f"[learned] {label or self.url}: {completed}/{total} ({time.perf_counter() - started_all:.1f}s)", file=sys.stderr, flush=True)
        return completed

    def rank_request(self, decision: Decision, limit: int = 60) -> list[RankedTool]:
        """Rank tools via the learned router (falling back to lexical ranking if configured)."""
        try:
            _decision, response, shortlist, rosters, _elapsed = self._query_model(decision.request, decision=decision)
        except LearnedRouterError:
            if not self.fallback_to_lexical:
                raise
            return super().rank_request(decision, limit=limit)
        route_kind, tool_list = _recover_truncated_response(response)
        if route_kind == "none":
            return []
        verified = resolve_tool_nodes(self.graph, tool_list, shortlist=shortlist, rosters=rosters)
        return _build_ranking(verified, shortlist, limit=limit)

    def route(
        self,
        request: str,
        k: int | None = None,
        token_budget: int | None = None,
        build_pack: bool = True,
        assume_unreal: bool = False,
    ) -> RouteResult:
        """Route one request through the learned model endpoint and build a verified pack."""
        started = time.perf_counter()
        try:
            decision, response, shortlist, rosters, query_ms = self._query_model(request)
        except LearnedRouterError as error:
            if not self.fallback_to_lexical:
                raise
            fallback = super().route(request, k=k, token_budget=token_budget, build_pack=build_pack, assume_unreal=assume_unreal)
            fallback.decision.reasons.append(f"learned router unavailable ({error}); fell back to lexical router")
            return fallback

        total_ms = max(query_ms, (time.perf_counter() - started) * 1000.0)
        return assemble_learned_result(
            self.graph,
            self,
            decision,
            response,
            shortlist,
            rosters=rosters,
            k=k,
            token_budget=token_budget,
            build_pack=build_pack,
            elapsed_ms=total_ms,
        )
