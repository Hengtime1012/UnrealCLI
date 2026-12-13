"""Catalog cards: a readable local copy of the tool catalog for people labeling an eval set.

The cards quote the engine's own tool descriptions, so they are written to a folder of
your choice on your machine and must not be committed or published.
"""

from __future__ import annotations

import os
import re

from ..graph.store import Graph
from ..signature import LEGEND, TypeTable, render_tool


def _safe(name: str) -> str:
    return re.sub(r"[^A-Za-z0-9_.\-]", "_", name)


def _first_sentence(text: str, limit: int) -> str:
    text = " ".join((text or "").split())
    if ". " in text:
        text = text.split(". ", 1)[0] + "."
    return text if len(text) <= limit else text[:limit].rsplit(" ", 1)[0] + "…"


def write_cards(graph: Graph, out_dir: str) -> dict[str, int]:
    os.makedirs(os.path.join(out_dir, "toolsets"), exist_ok=True)
    index_lines = ["# Tool index: one line per tool. Full signatures are in toolsets/<toolset>.txt", ""]
    tools_total = 0
    toolsets = list(graph.nodes("toolset"))
    for toolset in toolsets:
        tool_ids = [target for _kind, target, _weight in graph.out_edges(toolset.id, ["has_tool"])]
        tools = sorted(graph.nodes_by_ids(tool_ids).values(), key=lambda node: node.name)
        index_lines.append(f"## {toolset.key} ({len(tools)} tools): {_first_sentence(str(toolset.data.get('description') or ''), 200)}")
        table = TypeTable()
        card = [f"# {toolset.key}", " ".join(str(toolset.data.get("description") or "").split()), "", LEGEND, ""]
        for tool in tools:
            data = tool.data
            clone = "" if data.get("clone_of") in (None, tool.key) else f"  (same function as {data['clone_of']})"
            index_lines.append(f"{tool.key} [{data.get('access')}] {_first_sentence(str(data.get('description') or ''), 150)}{clone}")
            card.append(render_tool(tool.key, str(data.get("description") or ""), data.get("input"), data.get("output"), str(data.get("access") or ""), table, description_limit=600, parameter_limit=200))
            card.append("")
            tools_total += 1
        definitions = table.render()
        if definitions:
            card.append("Types:")
            card.extend("  " + line for line in definitions)
        with open(os.path.join(out_dir, "toolsets", _safe(toolset.key) + ".txt"), "w", encoding="utf-8") as handle:
            handle.write("\n".join(card) + "\n")
        index_lines.append("")
    with open(os.path.join(out_dir, "index.txt"), "w", encoding="utf-8") as handle:
        handle.write("\n".join(index_lines) + "\n")

    assets = sorted((node for node in graph.nodes("asset") if not node.data.get("external")), key=lambda node: node.key)
    with open(os.path.join(out_dir, "assets.txt"), "w", encoding="utf-8") as handle:
        handle.write("# Project assets: name, class, package path\n")
        for node in assets:
            handle.write(f"{node.name}\t{node.data.get('class')}\t{node.key}\n")
    return {"toolsets": len(toolsets), "tools": tools_total, "assets": len(assets)}
