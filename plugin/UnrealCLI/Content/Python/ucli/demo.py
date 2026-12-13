"""``ucli demo``: the whole pipeline on an invented catalog, with no engine and no index.

The tool catalog and the project in ``data/demo_snapshot.json`` are made up, and the unit
tests use the same file. Everything else is what a real install runs: the shipped
vocabulary, the decision engine, the knowledge graph and the prompt hook. The graph is
built in a temporary folder that is removed afterward, so nothing is left behind.

Each example prints what Claude Code would add to a prompt through ``ucli hook``. The
text comes from the hook's own function, called the way the hook calls it; the reasons
and the ranking come from the same router run.

Only the standard library is imported at the top: ``load_snapshot`` is also what the
tests read their fixtures through.
"""

from __future__ import annotations

import copy
import datetime
import json
import os
import shutil
import tempfile
import textwrap
from dataclasses import dataclass, field
from typing import Any, TextIO

DEMO_SNAPSHOT_PATH = os.path.join(os.path.dirname(os.path.abspath(__file__)), "data", "demo_snapshot.json")

#: The three examples: a change that names an asset, a question the project graph answers,
#: and a prompt the hook must stay out of.
EXAMPLES = (
    ("A change that names an asset", "set the gloss on PT_Red to 0.8"),
    ("A question the project graph answers", "what would break if I delete PT_Red?"),
    ("A prompt that is not about Unreal", "run the tests and fix what fails"),
)
PAYLOAD_LINES = 30  # lines of a payload shown before it is cut short (--full shows all of it)
PAYLOAD_TAIL = 2  # lines kept from the end of a cut payload: the example call
RANKED_LINES = 3  # tools listed with the reasons they were picked
REASON_LINES = 5
WIDTH = 88

_cached_snapshot: dict[str, Any] | None = None


def load_snapshot() -> dict[str, Any]:
    """The invented catalog and project, as a snapshot. Every call returns a fresh copy."""
    global _cached_snapshot
    if _cached_snapshot is None:
        with open(DEMO_SNAPSHOT_PATH, encoding="utf-8") as handle:
            _cached_snapshot = json.load(handle)
    return copy.deepcopy(_cached_snapshot)


def project_asset_names(snapshot: dict[str, Any]) -> list[str]:
    """Names of the demo project's assets (level actors saved in their own files left out)."""
    return [str(row.get("name")) for row in snapshot.get("assets") or [] if "/__ExternalActors__/" not in str(row.get("package"))]


@dataclass
class Example:
    """One request run through the router and the prompt hook."""

    title: str
    request: str
    payload: str  # what the hook adds to the prompt; empty when it stays silent
    tokens: int  # estimated size of the payload
    decision: dict[str, Any]
    ranked: list[dict[str, Any]] = field(default_factory=list)  # the tools the payload shows, best first, with why

    @property
    def silent(self) -> bool:
        return not self.payload

    def as_dict(self) -> dict[str, Any]:
        return {
            "title": self.title,
            "request": self.request,
            "silent": self.silent,
            "payload": self.payload,
            "payload_chars": len(self.payload),
            "payload_tokens_estimated": self.tokens,
            "decision": self.decision,
            "tools": self.ranked,
        }


def run_examples(requests: list[tuple[str, str]]) -> tuple[list[Example], dict[str, Any]]:
    """Build a throwaway graph from the demo catalog and run each ``(title, request)`` through it.

    Returns the examples and the build statistics. The graph's folder is removed before
    this returns, whatever happens. ``UCLI_HOOK=off`` is set aside meanwhile: the demo
    shows what the hook sends when it is on.
    """
    from .graph.build import build_database
    from .graph.store import Graph
    from .hook import context_for_prompt
    from .pack import HOOK_MAX_CHARS, build_pack
    from .router import Router
    from .tokens import make_counter

    snapshot = load_snapshot()
    snapshot["generated_at"] = datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds")
    counter = make_counter("ratio")
    folder = tempfile.mkdtemp(prefix="ucli_demo_")
    hook_switch = os.environ.pop("UCLI_HOOK", None)
    try:
        db_path = os.path.join(folder, "graph.db")
        stats = build_database(snapshot, db_path)
        examples = []
        for title, request in requests:
            # Exactly what `ucli hook` adds for this prompt in a new session.
            payload = context_for_prompt(request, folder, "", db_path=db_path)
            graph = Graph(db_path, readonly=True)
            try:
                router = Router(graph)
                result = router.route(request, build_pack=False)  # the hook's own call: no assume_unreal
                ranked = []
                if payload and not result.abstain:
                    _text, shown = build_pack(graph, result, result.decision.token_budget, router.counter, schema_mode=router.schema_mode, max_chars=HOOK_MAX_CHARS)
                    ranked = [{"tool": tool.name, "score": round(tool.score, 2), "role": tool.role, "why": list(tool.why)} for tool in shown]
                decision = result.decision.as_dict()
                if result.answer is not None:
                    decision["answer"] = result.answer.text
            finally:
                graph.close()
            examples.append(Example(title, request, payload, counter.count(payload) if payload else 0, decision, ranked))
        return examples, stats
    finally:
        if hook_switch is not None:
            os.environ["UCLI_HOOK"] = hook_switch
        shutil.rmtree(folder, ignore_errors=True)


# -- text output ---------------------------------------------------------------------------


def _intro(snapshot: dict[str, Any], stats: dict[str, Any], hook_was_off: bool) -> list[str]:
    catalog = stats.get("catalog") or {}
    names = project_asset_names(snapshot)
    about = (
        f"The tool catalog ({catalog.get('toolsets', 0)} toolsets, {catalog.get('tools', 0)} tools) and the project "
        f"({len(names)} assets: {', '.join(names)}) are made up for this demo: nothing in them comes from Unreal Engine, "
        "and no engine, model or network is used. The vocabulary, decision engine, knowledge graph and prompt hook are "
        "the shipped ones. Each example shows what `ucli hook` would add to a Claude Code prompt, and why."
    )
    lines = ["UnrealCLI demo: the real router on an INVENTED catalog", "", *textwrap.wrap(about, WIDTH)]
    if hook_was_off:
        lines += ["", *textwrap.wrap("(UCLI_HOOK=off is set here, which silences the real hook. The demo shows what it adds when it is on.)", WIDTH)]
    return lines


def _render(example: Example, number: int, total: int, full: bool) -> list[str]:
    decision = example.decision
    lines = [f"[{number}/{total}] {example.title}", f"  prompt   {example.request}"]
    head = f"intent={decision.get('intent')} (confidence {float(decision.get('confidence') or 0):.2f})"
    lines.append(f"  decided  {head}" + ("" if example.silent else f", route={decision.get('route')}"))
    reasons = [str(reason) for reason in decision.get("reasons") or []]
    for reason in reasons[:REASON_LINES]:
        lines.append(f"           {reason}")
    if len(reasons) > REASON_LINES:
        more = len(reasons) - REASON_LINES
        lines.append(f"           (and {more} more reason{'' if more == 1 else 's'})")
    if example.ranked:
        width = max(len(tool["tool"]) for tool in example.ranked[:RANKED_LINES])
        for index, tool in enumerate(example.ranked[:RANKED_LINES]):
            label = "ranked" if index == 0 else ""
            why = "; ".join(tool["why"]) or tool["role"]
            lines.append(f"  {label:7}  {tool['score']:5.2f}  {tool['tool']:{width}}  {why}")
        if len(example.ranked) > RANKED_LINES:
            lines.append(f"           (and {len(example.ranked) - RANKED_LINES} more tools in the payload)")
    if example.silent:
        lines.append("  The agent receives nothing from UnrealCLI: the hook stays silent and the prompt goes through as typed.")
        return lines
    payload = example.payload.splitlines()
    lines.append(f"  The agent receives {len(example.payload):,} characters (about {example.tokens:,} tokens, estimated) with the prompt:")
    if full or len(payload) <= PAYLOAD_LINES:
        return lines + [f"  | {line}" for line in payload]
    # Cut from the middle: the head (what the tools are) and the tail (the example call) stay.
    head, tail = payload[: PAYLOAD_LINES - 1 - PAYLOAD_TAIL], payload[-PAYLOAD_TAIL:]
    hidden = len(payload) - len(head) - len(tail)
    return lines + [f"  | {line}" for line in head] + [f"  | ... {hidden} more lines (ucli demo --full shows all of them) ..."] + [f"  | {line}" for line in tail]


#: A real project, in order: what README.md lists, with what each step does.
NEXT_STEPS = (
    ("ucli setup --project path/to/Game.uproject --dry-run", "shows every change setup would make, as a diff"),
    ("ucli setup --project path/to/Game.uproject", "plugin, route instruction, gateway, prompt hook"),
    ("ucli index --project path/to/Game.uproject", "builds the project index; no window opens"),
    ("ucli doctor --project path/to/Game.uproject", "checks each piece, with a fix for what is missing"),
)


def _outro(own_requests: bool) -> list[str]:
    lines = ["Next"]
    if not own_requests:
        lines += ["  Your own words, same invented catalog:", '    ucli demo --request "connect two nodes in MC_Crane"']
    width = max(len(command) for command, _what in NEXT_STEPS)
    lines.append("  A real project (Unreal Engine 5.9 or newer; close the editor before indexing):")
    lines += [f"    {command:{width}}  {what}" for command, what in NEXT_STEPS]
    return lines


def run_demo(out: TextIO, requests: list[str] | None = None, full: bool = False, as_json: bool = False) -> int:
    """``ucli demo``: print the examples (or the caller's own requests) and return an exit code."""
    hook_was_off = os.environ.get("UCLI_HOOK", "").lower() in ("off", "0", "false")
    chosen = [("Your request", text) for text in requests] if requests else list(EXAMPLES)
    examples, stats = run_examples(chosen)
    snapshot = load_snapshot()
    if as_json:
        payload = {
            "catalog": "invented: nothing in it comes from Unreal Engine",
            "toolsets": stats["catalog"].get("toolsets"),
            "tools": stats["catalog"].get("tools"),
            "assets": project_asset_names(snapshot),
            "examples": [example.as_dict() for example in examples],
            "next": [command for command, _what in NEXT_STEPS],
        }
        out.write(json.dumps(payload, indent=1) + "\n")
        return 0
    lines = _intro(snapshot, stats, hook_was_off)
    for number, example in enumerate(examples, 1):
        lines += ["", *_render(example, number, len(examples), full)]
    lines += ["", *_outro(bool(requests))]
    out.write("\n".join(lines) + "\n")
    return 0
