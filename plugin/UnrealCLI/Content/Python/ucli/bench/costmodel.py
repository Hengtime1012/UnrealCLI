"""A modeled cost comparison of ways to get an agent to the tools a task needs.

No model is called. For every labeled request the model's discovery conversation is
scripted, the text that would enter its context is sized from real payloads (measured on
a live editor by ``ucli bench capture``), and whole sessions are priced with prompt
caching.

**The task.** A multi-step request needs every tool its label lists. A single-step
request needs one correct first call; the label may accept several, and any of them will
do. A request that needs no tool needs nothing, but still pays for whatever was injected.

**The arms.**

``epic-oracle``
    Unreal's default tool search driven by an agent that never picks a wrong toolset or
    tool: ``list_toolsets`` (once per session), ``describe_toolsets`` for the right
    toolsets, ``describe_tools`` for the needed tools. For a single-step task it goes for
    the cheapest correct alternative. This is the best case of the stock flow, not a
    prediction of what a model does.
``epic-scripted``
    The same flow where the agent picks toolsets by keyword match on the listing (with
    the same synonym list the router has), a few at a time, and so describes wrong ones
    first. A pessimistic stand-in: a real model knows far more than a keyword matcher.
``listing-pinned``
    The ``list_toolsets`` text kept in the cached system prompt; one turn fewer.
``static-map``
    A name-only map of every tool kept in the cached system prompt (``ucli map``); the
    agent goes straight to ``describe_tools`` and is assumed to pick the right tool from
    names alone. The cheapest thing that needs no router, under a generous assumption.
``router-hook`` / ``router-hook-scripted`` / ``router-tool``
    This project's pack, injected with the prompt or returned by one ``route`` call. When
    the pack does not hold what the task needs, the arm pays the pack, one wasted call,
    and then discovery for what is missing: the way ``epic-oracle`` discovers
    (``router-hook``, ``router-tool``) or the way ``epic-scripted`` does
    (``router-hook-scripted``). Compare each with the stock arm that recovers the same way.
``router-hook+map``
    The pack together with the pinned name map: on a miss the agent goes straight to
    ``describe_tools`` for what is missing, as ``static-map`` does.
``router-json``
    The same pack with exact input schemas instead of compact signatures.
``bm25-pack``
    The same pack built by plain text search: no vocabulary, no graph grounding and no
    first-step tools in retrieval. (The decision engine still classifies the request.)
``oracle-pack``
    A pack holding exactly the needed tools: the floor for any pack-based approach.

**Who picks the tool.** ``epic-oracle``, ``listing-pinned`` and ``static-map`` assume the
model never picks a wrong toolset or tool, which nobody measured; the router arms are
charged their own measured misses. ``Assumptions.selection_error`` relaxes that: with the
given probability a task first goes down a wrong path whenever the model chooses unaided
(one wrong toolset or tool described, one wasted call). The same tasks err in every arm.
Running the model at several values shows how good unaided selection has to be for a
pinned map to beat the router.

A graph answer is not credited as a finished task: answers are not checked for
correctness here, and the pack itself says to check against the live project, so the
arm still pays for that call.

**The hook's session cap.** The shipped hook adds at most ``hook.SESSION_CHAR_CAP``
characters to one session: a pack that would take a session past that is not sent. The
arms that inject packs model this. Such a request gets no pack and is recovered the way
that arm recovers from any miss. It matters only in long sessions.

**Sessions.** One-request sessions price every request of the pool once. Longer sessions
are random draws from the pool (``sessions_per_size`` of them, seeded). Discovery that an
earlier request already did is not paid for again, and a pack is charged only when it
brings at least one tool the session has not seen (then whole). A session's miss rate is
therefore lower than the share of requests whose own pack lacks something.

Everything is an estimate under stated assumptions (``Assumptions``). Characters are
exact; tokens are characters divided by a ratio; dollars follow from tokens and list
prices. Treat the output as the shape of the trade-off, not as a measured bill.
"""

from __future__ import annotations

import argparse
import datetime
import json
import math
import random
from dataclasses import asdict, dataclass, field
from typing import Any

from ..cost import PRICE_SOURCE, Turn, price_for, session_cost
from ..graph.store import Graph
from ..hook import SESSION_CHAR_CAP
from ..lexicon import Lexicon
from ..pack import HEADER_CALL, HEADER_CANDIDATES
from ..paths import existing_db_path
from ..router import Router, RouterConfig
from ..signature import LEGEND, SignatureSyntaxError, TypeNode, TypeTable, normalize_schema, parse_signature, render_tool
from ..text import terms
from ..tokens import CHARS_PER_TOKEN
from .evalset import EvalItem, file_hash, load_items, provenance, summarize

ARMS = (
    "epic-oracle",
    "epic-scripted",
    "listing-pinned",
    "static-map",
    "router-hook",
    "router-hook-scripted",
    "router-tool",
    "router-hook+map",
    "router-json",
    "bm25-pack",
    "oracle-pack",
)
MODELS = ("claude-opus-5-5", "claude-sonnet-5-5", "claude-haiku-5-5")
# arm -> (which router builds the pack, how a miss is recovered)
PACK_ARMS = {
    "router-hook": ("router", "oracle"),
    "router-hook-scripted": ("router", "scripted"),
    "router-tool": ("router", "oracle"),
    "router-hook+map": ("router", "map"),
    "router-json": ("json", "oracle"),
    "bm25-pack": ("bm25", "oracle"),
}
INJECTING_ARMS = frozenset({"router-hook", "router-hook-scripted", "router-hook+map", "router-json", "bm25-pack"})
MAP_ARMS = frozenset({"static-map", "router-hook+map"})  # the name map sits in the cached prefix


@dataclass
class Assumptions:
    chars_per_token: float = CHARS_PER_TOKEN
    prefix_tokens: int = 20000  # system prompt and tool definitions of the harness, the same in every arm
    output_tokens_per_turn: int = 150  # what the model writes on a turn that calls a tool
    result_tokens: int = 150  # the result of a real tool call (and of a wasted one)
    scripted_batch: int = 2  # toolsets the scripted agent describes per turn
    scripted_rounds: int = 3  # rounds of keyword guesses before the scripted agent finds the right toolset
    warm_prefix: bool = False  # True: the harness prefix (and a pinned listing or map) is already cached when a session starts
    selection_error: float = 0.0  # chance that a task first goes down a wrong path when the model picks tools unaided


@dataclass
class Task:
    """One request as the cost model sees it."""

    item: EvalItem
    kind: str  # "tools" | "none" (no tool needed)
    targets: list[str] = field(default_factory=list)  # what the stock arms discover


@dataclass
class SessionState:
    listing_seen: bool = False
    toolsets_described: set[str] = field(default_factory=set)
    tools_known: set[str] = field(default_factory=set)  # schema or signature already in context
    packed: set[str] = field(default_factory=set)
    hook_chars: int = 0  # what the prompt hook has added to this session so far


@dataclass
class TaskPlan:
    """What one task adds to the conversation in one arm."""

    injected_chars: int = 0  # arrives with the user's message (a hook pack)
    discovery_chars: list[int] = field(default_factory=list)  # one entry per discovery turn
    needs_tool_call: bool = True
    miss: bool = False

    @property
    def added_chars(self) -> int:
        return self.injected_chars + sum(self.discovery_chars)


class CostModel:
    def __init__(self, graph: Graph, sizes: dict[str, Any], assumptions: Assumptions | None = None) -> None:
        self.graph = graph
        self.sizes = sizes
        self.a = assumptions or Assumptions()
        self.lexicon = Lexicon.load()
        self.routers = {
            "router": Router(graph, self.lexicon),
            "bm25": Router(graph, self.lexicon, RouterConfig.lexical_only()),
            "json": Router(graph, self.lexicon),
        }
        self.routers["json"].schema_mode = "json"
        self._route_cache: dict[tuple[str, str, bool], Any] = {}
        self.listing_chars = int(sizes["list_toolsets_chars"])
        self.toolset_chars = {name: int(entry["describe_chars"]) for name, entry in sizes["toolsets"].items()}
        self.tool_chars = {name: int(value) for name, value in sizes["describe_tools_chars"].items()}
        self._listing_index = self._build_listing_index()
        self.mean_toolset_chars = round(sum(self.toolset_chars.values()) / max(1, len(self.toolset_chars)))
        self.mean_tool_chars = round(sum(self.tool_chars.values()) / max(1, len(self.tool_chars)))
        self._draws: dict[str, float] = {}

    def errs(self, item: EvalItem) -> bool:
        """Does the model first pick wrong on this task when it chooses unaided? The same tasks err in every arm."""
        if self.a.selection_error <= 0:
            return False
        if item.id not in self._draws:
            self._draws[item.id] = random.Random(f"selection:{item.id}").random()
        return self._draws[item.id] < self.a.selection_error

    @property
    def wasted_call_chars(self) -> int:
        return round(self.a.result_tokens * self.a.chars_per_token)

    # -- helpers -----------------------------------------------------------------------

    def tokens(self, chars: float) -> float:
        return chars / self.a.chars_per_token

    def toolset_of(self, tool_name: str) -> str:
        node = self.graph.node("tool", tool_name)
        return str(node.data.get("toolset")) if node else tool_name.rsplit(".", 1)[0]

    def describe_tool_chars(self, tool_name: str) -> int:
        if tool_name in self.tool_chars:
            return self.tool_chars[tool_name]
        node = self.graph.node("tool", tool_name)
        return int(node.data.get("describe_chars") or 1300) if node else 1300

    def clone(self, tool_name: str) -> str:
        node = self.graph.node("tool", tool_name)
        return str(node.data.get("clone_of") or tool_name) if node else tool_name

    def exists(self, tool_name: str) -> bool:
        return self.graph.node("tool", tool_name) is not None

    def task_for(self, item: EvalItem) -> Task | None:
        """The task behind a request, or None when its labels cannot be scored on this catalog."""
        if item.expected_route == "none":
            return Task(item, "none")
        if item.multi_step:
            if not all(self.exists(name) for name in item.gold_all):
                return None
            return Task(item, "tools", list(item.gold_all))
        alternatives = [name for name in (item.gold_any or item.gold_fallback) if self.exists(name)]
        if not alternatives:
            return None
        # The best case for the stock flow: of the correct first calls, the cheapest to discover.
        cheapest = min(alternatives, key=lambda name: (self.toolset_chars.get(self.toolset_of(name), 5300) + self.describe_tool_chars(name), name))
        return Task(item, "tools", [cheapest])

    def _build_listing_index(self) -> dict[str, dict[str, float]]:
        """Term weights per toolset from what ``list_toolsets`` shows: name and description."""
        index: dict[str, dict[str, float]] = {}
        for node in self.graph.nodes("toolset"):
            bag: dict[str, float] = {}
            for term in terms(f"{node.key} {node.data.get('description') or ''}"):
                bag[term] = bag.get(term, 0.0) + 1.0
            index[node.key] = bag
        return index

    def rank_toolsets_from_listing(self, text: str) -> list[str]:
        """Toolsets a keyword-matching agent would try after reading the listing, best first.

        Only toolsets that share a word with the request (or with a synonym of one of its
        words, from the same list the router uses) are returned: an agent does not open
        toolsets at random.
        """
        query = set(terms(text))
        for term in list(query):
            query.update(self.lexicon.synonyms.get(term, ()))
        count = len(self._listing_index)
        frequency: dict[str, int] = {}
        for bag in self._listing_index.values():
            for term in bag:
                frequency[term] = frequency.get(term, 0) + 1
        mean_length = sum(sum(bag.values()) for bag in self._listing_index.values()) / max(1, count)
        scored = []
        for name, bag in self._listing_index.items():
            length = sum(bag.values()) or 1.0
            score = sum(math.log(1.0 + count / frequency[term]) * bag[term] / (bag[term] + 1.2 * (0.25 + 0.75 * length / mean_length)) for term in query if term in bag)
            if score > 0:
                scored.append((-score, name))
        return [name for _score, name in sorted(scored)]

    def route(self, kind: str, text: str, asked: bool = False) -> Any:
        """The route for a request. ``asked`` is the model calling the route tool itself;
        otherwise it is the prompt hook, which stays silent when nothing ties the prompt to Unreal."""
        key = (kind, text, asked)
        if key not in self._route_cache:
            self._route_cache[key] = self.routers[kind].route(text, assume_unreal=asked)
        return self._route_cache[key]

    def oracle_pack_chars(self, needed: list[str]) -> int:
        table = TypeTable()
        lines = ["[unrealcli]", HEADER_CANDIDATES, HEADER_CALL, LEGEND, ""]
        seen_toolsets: set[str] = set()
        for name in needed:
            node = self.graph.node("tool", name)
            if node is None:
                continue
            toolset = str(node.data.get("toolset"))
            if toolset not in seen_toolsets:
                seen_toolsets.add(toolset)
                lines.append(toolset)
            lines.append("  " + render_tool(str(node.data.get("short")), str(node.data.get("description") or ""), node.data.get("input"), node.data.get("output"), str(node.data.get("access") or ""), table).replace("\n", "\n  "))
        lines.extend("  " + line for line in table.render())
        return len("\n".join(lines))

    # -- discovery ---------------------------------------------------------------------

    def _describe_tools(self, needed: list[str], state: SessionState) -> list[int]:
        tools = [name for name in needed if name not in state.tools_known]
        if not tools:
            return []
        state.tools_known.update(tools)
        return [sum(self.describe_tool_chars(name) for name in tools)]

    def _stock_discovery(self, needed: list[str], state: SessionState, with_listing: bool = True, with_toolsets: bool = True, wrong_first: bool = False) -> list[int]:
        """The stock flow: the listing, the right toolsets, the needed tools.

        With ``wrong_first`` the model first picks wrong: it describes a toolset (or, from
        a name map, a tool) of average size, calls it, and only then finds the right one.
        """
        steps: list[int] = []
        if with_listing and not state.listing_seen:
            steps.append(self.listing_chars)
            state.listing_seen = True
        if wrong_first and any(name not in state.tools_known for name in needed):
            steps.append(self.mean_toolset_chars if with_toolsets else self.mean_tool_chars)
            steps.append(self.wasted_call_chars)
        if with_toolsets:
            toolsets = sorted({self.toolset_of(name) for name in needed} - state.toolsets_described)
            if toolsets:
                steps.append(sum(self.toolset_chars.get(name, 5300) for name in toolsets))
                state.toolsets_described.update(toolsets)
        return steps + self._describe_tools(needed, state)

    def _scripted_discovery(self, needed: list[str], text: str, state: SessionState) -> list[int]:
        """The stock flow with keyword guesses: wrong toolsets are described before the right ones."""
        steps: list[int] = []
        if not state.listing_seen:
            steps.append(self.listing_chars)
            state.listing_seen = True
        wanted = {self.toolset_of(name) for name in needed}
        guesses = [name for name in self.rank_toolsets_from_listing(text) if name not in state.toolsets_described]
        rounds = 0
        while not wanted <= state.toolsets_described and rounds < self.a.scripted_rounds and guesses:
            batch, guesses = guesses[: self.a.scripted_batch], guesses[self.a.scripted_batch:]
            steps.append(sum(self.toolset_chars.get(name, 5300) for name in batch))
            state.toolsets_described.update(batch)
            rounds += 1
        missing = sorted(wanted - state.toolsets_described)
        if missing:
            # Out of guesses: the agent finds the right toolset on its next try.
            steps.append(sum(self.toolset_chars.get(name, 5300) for name in missing))
            state.toolsets_described.update(missing)
        return steps + self._describe_tools(needed, state)

    # -- per-arm plans -----------------------------------------------------------------

    def plan(self, arm: str, task: Task, state: SessionState) -> TaskPlan:
        item = task.item
        if task.kind == "none" and arm not in INJECTING_ARMS:
            # Nothing to discover and nothing injected. (The model is assumed not to call
            # the route tool for a question that needs no tool.)
            return TaskPlan(needs_tool_call=False)
        needed = task.targets
        wrong = self.errs(item)
        if arm == "epic-oracle":
            return TaskPlan(discovery_chars=self._stock_discovery(needed, state, wrong_first=wrong))
        if arm == "listing-pinned":
            return TaskPlan(discovery_chars=self._stock_discovery(needed, state, with_listing=False, wrong_first=wrong))
        if arm == "static-map":
            return TaskPlan(discovery_chars=self._stock_discovery(needed, state, with_listing=False, with_toolsets=False, wrong_first=wrong))
        if arm == "epic-scripted":
            return TaskPlan(discovery_chars=self._scripted_discovery(needed, item.text, state))
        if arm == "oracle-pack":
            fresh = [name for name in needed if name not in state.packed]
            state.packed.update(needed)
            return TaskPlan(injected_chars=self.oracle_pack_chars(fresh) if fresh else 0)

        kind, recovery = PACK_ARMS[arm]
        result = self.route(kind, item.text, asked=arm == "router-tool")
        pack_names = {tool.name for tool in result.tools}
        plan = TaskPlan()
        already_sent = bool(pack_names) and pack_names <= state.packed
        if arm == "router-tool":
            plan.discovery_chars.append(len(result.pack) or 60)  # one route call, even when it has little to say
        else:
            chars = 0 if already_sent else len(result.pack)
            if state.hook_chars + chars > SESSION_CHAR_CAP:
                # The hook sends nothing that would take the session past its cap: the model
                # never sees this pack, and the request is recovered like any other miss.
                pack_names, chars = set(), 0
            state.hook_chars += chars
            plan.injected_chars = chars
        state.packed.update(pack_names)
        state.tools_known.update(pack_names)
        if task.kind == "none":
            plan.needs_tool_call = False  # whatever was injected is paid for; nothing else happens
            return plan
        known = {self.clone(name) for name in state.tools_known}
        if item.satisfied_by(known, self.clone):
            return plan
        # The pack did not hold what the task needs. If it held none of it, the model
        # first wastes a call on a candidate (or on saying none fits); if it held part,
        # the model uses that part. Either way it then discovers what is missing.
        plan.miss = True
        missing = [name for name in needed if self.clone(name) not in known] or needed
        if len(missing) == len(needed):
            plan.discovery_chars.append(self.wasted_call_chars)
        if recovery == "scripted":
            plan.discovery_chars.extend(self._scripted_discovery(missing, item.text, state))
        elif recovery == "map":
            plan.discovery_chars.extend(self._stock_discovery(missing, state, with_listing=False, with_toolsets=False, wrong_first=wrong))
        else:
            plan.discovery_chars.extend(self._stock_discovery(missing, state, wrong_first=wrong))
        return plan

    # -- sessions ----------------------------------------------------------------------

    def static_prefix_chars(self, arm: str, tool_map_chars: int) -> int:
        if arm in MAP_ARMS:
            return tool_map_chars
        if arm == "listing-pinned":
            return self.listing_chars
        return 0

    def simulate(self, arm: str, tasks: list[Task], tool_map_chars: int) -> dict[str, Any]:
        state = SessionState(listing_seen=arm == "listing-pinned")
        turns: list[Turn] = []
        added_chars = 0
        discovery_turns = 0
        misses = 0
        tool_tasks = 0
        out = float(self.a.output_tokens_per_turn)
        for task in tasks:
            plan = self.plan(arm, task, state)
            added_chars += plan.added_chars
            discovery_turns += len(plan.discovery_chars)
            misses += int(plan.miss)
            tool_tasks += int(task.kind == "tools")
            turns.append(Turn(self.tokens(len(task.item.text) + plan.injected_chars), out))
            for chars in plan.discovery_chars:
                turns.append(Turn(self.tokens(chars), out))
            if plan.needs_tool_call:
                turns.append(Turn(float(self.a.result_tokens), out))
        prefix = self.a.prefix_tokens + self.tokens(self.static_prefix_chars(arm, tool_map_chars))
        warm = prefix if self.a.warm_prefix else 0.0
        costs = {}
        for model in MODELS:
            price = price_for(model)
            costs[model] = {
                "cached": session_cost(turns, price, prefix, caching=True, warm_prefix_tokens=warm).total_cost,
                "uncached": session_cost(turns, price, prefix, caching=False).total_cost,
            }
        return {
            "tasks": len(tasks),
            "tool_tasks": tool_tasks,
            "added_chars": added_chars + self.static_prefix_chars(arm, tool_map_chars),
            "discovery_turns": discovery_turns,
            "requests": len(turns),
            "misses": misses,
            "costs": costs,
        }


def run_cost_model(graph: Graph, items: list[EvalItem], sizes: dict[str, Any], assumptions: Assumptions, session_sizes: list[int], seed: int = 7, sessions_per_size: int = 300) -> dict[str, Any]:
    from ..cli import tool_map

    model = CostModel(graph, sizes, assumptions)
    tool_map_chars = len(tool_map(graph))
    tasks: list[Task] = []
    skipped: list[str] = []
    for item in items:
        task = model.task_for(item)
        if task is None:
            skipped.append(item.id)
        else:
            tasks.append(task)
    generator = random.Random(seed)
    results: dict[str, Any] = {
        "arms": {},
        "tool_map_chars": tool_map_chars,
        "tasks_in_pool": len(tasks),
        "sessions": {"sampled_per_size": sessions_per_size, "seed": seed, "hook_session_cap_chars": SESSION_CHAR_CAP},
        "pool": {
            "tool_tasks": sum(1 for task in tasks if task.kind == "tools"),
            "multi_step": sum(1 for task in tasks if task.kind == "tools" and task.item.multi_step),
            "no_tool_requests": sum(1 for task in tasks if task.kind == "none"),
            "skipped_no_scorable_label": skipped,
        },
    }
    for size in session_sizes:
        if size == 1:
            sessions = [[task] for task in tasks]  # every request once, exactly
        else:
            sessions = [generator.sample(tasks, size) if size <= len(tasks) else [generator.choice(tasks) for _ in range(size)] for _ in range(sessions_per_size)]
        for arm in ARMS:
            totals = {"added_chars": 0.0, "discovery_turns": 0.0, "requests": 0.0, "misses": 0.0, "tool_tasks": 0.0}
            costs = {name: {"cached": 0.0, "uncached": 0.0} for name in MODELS}
            task_count = 0
            for session in sessions:
                outcome = model.simulate(arm, session, tool_map_chars)
                task_count += outcome["tasks"]
                for key in totals:
                    totals[key] += outcome[key]
                for name in MODELS:
                    for mode in ("cached", "uncached"):
                        costs[name][mode] += outcome["costs"][name][mode]
            results["arms"].setdefault(arm, {})[str(size)] = {
                "added_chars_per_task": round(totals["added_chars"] / task_count),
                "added_tokens_per_task_est": round(totals["added_chars"] / task_count / assumptions.chars_per_token),
                "discovery_turns_per_task": round(totals["discovery_turns"] / task_count, 3),
                "requests_per_task": round(totals["requests"] / task_count, 3),
                # Share of the requests that need a tool for which the pack, together with what
                # earlier requests of the session brought into context, did not hold what the task needs.
                "miss_rate": round(totals["misses"] / totals["tool_tasks"], 4) if totals["tool_tasks"] else 0.0,
                "usd_per_task": {name: {mode: round(costs[name][mode] / task_count, 6) for mode in ("cached", "uncached")} for name in MODELS},
            }
    return results


def signature_round_trip(graph: Graph) -> dict[str, int]:
    """Print every tool the way a pack does, read it back, and count shapes that changed.

    Two checks per tool: schema -> tree -> schema (the tree keeps everything the schema
    says) and printed entry -> parser -> call shape (the text keeps what a call needs).
    """
    by_toolset: dict[str, list[Any]] = {}
    for node in graph.nodes("tool"):
        by_toolset.setdefault(str(node.data.get("toolset")), []).append(node)
    checked = tree_mismatches = text_mismatches = raw_parameters = 0
    for nodes in by_toolset.values():
        table = TypeTable()
        printed = [
            (node, render_tool(str(node.data.get("short")), str(node.data.get("description") or ""), node.data.get("input"), node.data.get("output"), str(node.data.get("access") or ""), table))
            for node in nodes
        ]  # print the whole toolset first: named types are defined once and shared
        for node, text in printed:
            checked += 1
            schema = node.data.get("input") or {"type": "object", "properties": {}}
            tree = TypeNode.parse(schema)
            if tree.to_schema() != normalize_schema(schema):
                tree_mismatches += 1
            # A parameter the notation does not model is printed as its exact JSON instead.
            raw_parameters += sum(1 for item in tree.fields if item.type.kind == "raw") if tree.kind in ("object", "struct") else int(tree.kind == "raw")
            try:
                name, shape = parse_signature(text, table.definitions)
                same = name == str(node.data.get("short")) and shape == tree.shape()
            except SignatureSyntaxError:
                same = False
            text_mismatches += 0 if same else 1
    return {"tools": checked, "schema_tree_mismatches": tree_mismatches, "signature_text_mismatches": text_mismatches, "parameters_printed_as_exact_json": raw_parameters}


def catalog_sizes(graph: Graph, sizes: dict[str, Any] | None) -> dict[str, Any]:
    from ..cli import tool_map

    tools = list(graph.nodes("tool"))
    definitions = sum(int(node.data.get("call_chars") or 0) for node in tools)
    described = sum(int(node.data.get("describe_chars") or 0) for node in tools)
    compact = 0
    by_toolset: dict[str, list[Any]] = {}
    for node in tools:
        by_toolset.setdefault(str(node.data.get("toolset")), []).append(node)
    for nodes in by_toolset.values():
        table = TypeTable()
        for node in nodes:
            compact += len(render_tool(str(node.data.get("short")), str(node.data.get("description") or ""), node.data.get("input"), node.data.get("output"), str(node.data.get("access") or ""), table)) + 1
        compact += sum(len(line) + 1 for line in table.render())
    asset_meta = graph.get_meta("assets") or {}
    out: dict[str, Any] = {
        "engine_version": graph.get_meta("engine_version"),
        "toolsets": graph.count("toolset"),
        "tools": len(tools),
        "project_assets": asset_meta.get("assets") if isinstance(asset_meta, dict) else None,
        "chars_per_token": CHARS_PER_TOKEN,
        "eager_definitions_chars": definitions,
        "eager_definitions_tokens_est": round(definitions / CHARS_PER_TOKEN),
        "eager_share_of_1m_context": round(definitions / CHARS_PER_TOKEN / 1_000_000, 3),
        "all_descriptors_chars": described,
        "compact_signatures_chars": compact,
        "compact_vs_definitions": round(definitions / compact, 2) if compact else None,
        "static_name_map_chars": len(tool_map(graph)),
        "signature_round_trip": signature_round_trip(graph),
    }
    if sizes:
        toolset_sizes = sorted(int(entry["describe_chars"]) for entry in sizes["toolsets"].values())
        tool_sizes = sorted(int(value) for value in sizes["describe_tools_chars"].values())
        out.update(
            tool_search_tools_list_chars=sizes.get("tools_list_chars"),
            list_toolsets_chars=sizes.get("list_toolsets_chars"),
            describe_toolsets_total_chars=sum(toolset_sizes),
            describe_toolsets_mean_chars=round(sum(toolset_sizes) / len(toolset_sizes)) if toolset_sizes else None,
            describe_toolsets_max_chars=toolset_sizes[-1] if toolset_sizes else None,
            describe_tools_total_chars=sum(tool_sizes),
            describe_tools_mean_chars=round(sum(tool_sizes) / len(tool_sizes)) if tool_sizes else None,
            describe_tools_max_chars=tool_sizes[-1] if tool_sizes else None,
            compact_vs_describe_tools=round(sum(tool_sizes) / compact, 2) if compact else None,
            measured_on=sizes.get("server"),
            measured_at=sizes.get("measured_at"),
        )
    return out


def _load_sizes(path: str | None) -> dict[str, Any]:
    if not path:
        raise SystemExit("give --capture <payload sizes JSON> (create it with: ucli bench capture --out <file>)")
    with open(path, encoding="utf-8") as handle:
        return json.load(handle)


def run_catalog_command(args: argparse.Namespace) -> int:
    graph = Graph(existing_db_path(args.db), readonly=True)
    sizes = _load_sizes(args.capture) if args.capture else None
    table = catalog_sizes(graph, sizes)
    graph.close()
    for key, value in table.items():
        print(f"{key:36} {value:,}" if isinstance(value, int) else f"{key:36} {value}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(table, handle, indent=1)
    return 0


def run_cost_command(args: argparse.Namespace) -> int:
    graph = Graph(existing_db_path(args.db), readonly=True)
    sizes = _load_sizes(args.capture)
    items = load_items(args.eval, args.split)
    assumptions = Assumptions(
        chars_per_token=args.chars_per_token,
        prefix_tokens=args.prefix_tokens,
        output_tokens_per_turn=args.output_tokens,
        warm_prefix=bool(getattr(args, "warm_prefix", False)),
        selection_error=float(getattr(args, "selection_error", 0.0) or 0.0),
    )
    session_sizes = [int(part) for part in str(args.sessions).split(",") if part.strip()]
    results = run_cost_model(graph, items, sizes, assumptions, session_sizes, seed=args.seed)
    engine_version = graph.get_meta("engine_version")
    graph.close()
    results["meta"] = {
        "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
        "eval_file": args.eval.replace("\\", "/").rsplit("/", 1)[-1],
        "eval_hash": file_hash(args.eval),
        "split": args.split,
        "eval": summarize(items),
        "engine_version": engine_version,
        "payload_sizes_measured_at": sizes.get("measured_at"),
        "assumptions": asdict(assumptions),
        "prices": PRICE_SOURCE,
        "produced_by": provenance(),
        "note": "Modeled, not measured: scripted discovery, estimated tokens (characters / ratio), list prices. No model was called.",
    }
    pool = results["pool"]
    print(f"cost model on {results['meta']['eval_file']} [{args.split}]: {pool['tool_tasks']} requests that need a tool ({pool['multi_step']} multi-step), "
          f"{pool['no_tool_requests']} that need none, {len(pool['skipped_no_scorable_label'])} skipped; "
          f"{assumptions.chars_per_token:g} chars/token, {assumptions.prefix_tokens:,} prefix tokens ({'warm' if assumptions.warm_prefix else 'cold'}), {assumptions.output_tokens_per_turn} output tokens/turn, unaided selection error {assumptions.selection_error:g}")
    for size in session_sizes:
        print(f"\nsessions of {size} request(s), per request:")
        print(f"  {'arm':22} {'chars added':>12} {'tokens (est)':>13} {'disc. turns':>12} {'miss':>6} {'opus $':>9} {'sonnet $':>9} {'haiku $':>9} {'opus $ uncached':>16}")
        for arm in ARMS:
            row = results["arms"][arm][str(size)]
            usd = row["usd_per_task"]
            print(f"  {arm:22} {row['added_chars_per_task']:>12,} {row['added_tokens_per_task_est']:>13,} {row['discovery_turns_per_task']:>12.2f} {row['miss_rate']:>6.2f} "
                  f"{usd['claude-opus-5-5']['cached']:>9.4f} {usd['claude-sonnet-5-5']['cached']:>9.4f} {usd['claude-haiku-5-5']['cached']:>9.5f} {usd['claude-opus-5-5']['uncached']:>16.4f}")
    if args.out:
        with open(args.out, "w", encoding="utf-8") as handle:
            json.dump(results, handle, indent=1)
        print(f"\nwrote {args.out}")
    return 0
