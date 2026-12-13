"""Which of the old UE 5.7 bridge commands does the engine now cover itself?

UnrealCLI began as a C++ bridge with 323 editor commands. Unreal Engine 5.9 ships its
own toolsets, so each legacy command is either redundant now or still unique. This
module proposes an answer for every command by searching the engine's catalog with the
command's own name:

* ``same name``   a tool with the same name exists in a toolset of the same area;
* ``close``       the best match scores well and does the same kind of thing;
* ``none found``  nothing in the catalog looks like it.

It is a text match, not a judgment: treat ``close`` as "look here first" and review the
table before retiring anything.

A reviewed table (``evals/legacy/coverage_ue59.json``) records the judgment made afterward:
each command marked ``covered``, ``partial`` or ``unique`` with the engine tool that does
the job. ``check_reviewed`` verifies that table against the catalog and the registry, and
``render_reviewed`` prints the published page from it.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Any

from .catalog import Catalog
from .graph.store import Graph
from .lexicon import Lexicon
from .router import Router
from .text import normalize_name, split_identifier, terms

SAME_NAME = "same name"
CLOSE = "close"
NONE = "none found"
CLOSE_COVERAGE = 0.99  # every word of the command's name appears in the engine tool's own text


def lexicon_verb(lexicon: Lexicon, short_name: str) -> str:
    return lexicon.tool_verb_class(short_name) or ""

# Legacy domain names that differ from the words the lexicon knows.
_DOMAIN_WORDS = {
    "umg": "widget blueprint ui",
    "staticmesh": "static mesh",
    "skeletalmesh": "skeletal mesh",
    "controlrig": "control rig",
    "sourcecontrol": "source control",
    "chooser": "chooser table",
    "ai": "behavior tree blackboard ai",
    "data": "data table",
    "render": "movie render",
    "health": "",
    "asset": "asset",
}


@dataclass
class CoverageRow:
    command: str  # "blueprint.add_variable"
    domain: str
    status: str
    tool: str  # nearest engine tool, full name ("" when none)
    score: float
    alternatives: list[str]

    def as_dict(self) -> dict[str, Any]:
        return {"command": self.command, "domain": self.domain, "status": self.status, "tool": self.tool, "score": round(self.score, 2), "alternatives": self.alternatives}


def coverage(graph: Graph, legacy: Catalog, lexicon: Lexicon | None = None) -> list[CoverageRow]:
    router = Router(graph, lexicon)
    rows: list[CoverageRow] = []
    for tool in legacy.tools.values():
        domain = tool.toolset.split(".", 1)[-1]
        words = " ".join(split_identifier(tool.short_name))
        request = f"{words} {_DOMAIN_WORDS.get(domain, domain)}".strip()
        decision = router.engine.decide(request)
        ranking = [item for item in router.rank(decision, limit=12) if item.node.data.get("provider") != "ucli-bridge"]
        wanted = normalize_name(tool.short_name)
        name_terms = set(terms(words))
        verb = lexicon_verb(router.lexicon, tool.short_name)

        def name_coverage(item: Any) -> float:
            """Share of the command's own words found in the engine tool's name and description."""
            own = set(terms(f"{item.node.name} {item.node.data.get('description') or ''}"))
            return len(name_terms & own) / len(name_terms) if name_terms else 0.0

        same = next((item for item in ranking if normalize_name(item.node.name) == wanted), None)
        scored = sorted(ranking, key=lambda item: (-name_coverage(item), -item.score))
        best = same or (scored[0] if scored else None)
        if same is not None:
            status = SAME_NAME
        elif best is not None and name_coverage(best) >= CLOSE_COVERAGE and (not verb or lexicon_verb(router.lexicon, best.node.name) in ("", verb)):
            status = CLOSE
        else:
            status = NONE
        rows.append(
            CoverageRow(
                command=tool.name.split(".", 1)[-1],
                domain=domain,
                status=status,
                tool=best.name if best is not None and status != NONE else "",
                score=best.score if best is not None else 0.0,
                alternatives=[item.name for item in ranking[:3] if best is None or item.name != best.name][:2],
            )
        )
    return rows


def summarize(rows: list[CoverageRow]) -> dict[str, dict[str, int]]:
    table: dict[str, dict[str, int]] = {}
    for row in rows:
        counts = table.setdefault(row.domain, {SAME_NAME: 0, CLOSE: 0, NONE: 0})
        counts[row.status] += 1
    return dict(sorted(table.items()))


def render_markdown(rows: list[CoverageRow], engine_version: str) -> str:
    summary = summarize(rows)
    totals = {status: sum(counts[status] for counts in summary.values()) for status in (SAME_NAME, CLOSE, NONE)}
    lines = [
        "# Legacy bridge commands vs. Unreal Engine 5.9 toolsets",
        "",
        f"Generated by `ucli legacy-coverage` against the tool catalog of engine build `{engine_version}`.",
        "It matches each legacy command's name against the engine's tools. It is a text match, not a",
        "review: `close` means \"look here first\", not \"proven equivalent\".",
        "",
        f"Of {len(rows)} legacy commands: **{totals[SAME_NAME]}** have an engine tool of the same name, "
        f"**{totals[CLOSE]}** have a close match, **{totals[NONE]}** have no match.",
        "",
        "| Legacy area | Commands | Same name | Close | None found |",
        "|---|---:|---:|---:|---:|",
    ]
    for domain, counts in summary.items():
        lines.append(f"| {domain} | {sum(counts.values())} | {counts[SAME_NAME]} | {counts[CLOSE]} | {counts[NONE]} |")
    lines += ["", "## Every command", "", "| Legacy command | Status | Nearest engine tool |", "|---|---|---|"]
    for row in sorted(rows, key=lambda item: (item.domain, item.command)):
        lines.append(f"| `{row.command}` | {row.status} | {('`' + row.tool + '`') if row.tool else ''} |")
    return "\n".join(lines) + "\n"


# -- the reviewed table ------------------------------------------------------------------

COVERED = "covered"
PARTIAL = "partial"
UNIQUE = "unique"
REVIEWED_STATUSES = (COVERED, PARTIAL, UNIQUE)


def legacy_commands(legacy: Catalog) -> list[str]:
    """Command names as the old registry spells them: ``blueprint.add_variable``."""
    return sorted(tool.name.split(".", 1)[-1] for tool in legacy.tools.values())


def check_reviewed(graph: Graph, legacy: Catalog, rows: list[dict[str, Any]]) -> dict[str, list[str]]:
    """Problems in a reviewed table: commands missing or unknown, tools that do not exist."""
    commands = set(legacy_commands(legacy))
    seen: set[str] = set()
    problems: dict[str, list[str]] = {"missing_commands": [], "unknown_commands": [], "duplicate_commands": [], "unknown_tools": [], "bad_status": [], "status_without_tool": []}
    for row in rows:
        command = str(row.get("command") or "")
        status = str(row.get("status") or "")
        tool = str(row.get("engine_tool") or "")
        if command not in commands:
            problems["unknown_commands"].append(command)
        elif command in seen:
            problems["duplicate_commands"].append(command)
        seen.add(command)
        if status not in REVIEWED_STATUSES:
            problems["bad_status"].append(command)
        if tool and graph.node("tool", tool) is None:
            problems["unknown_tools"].append(f"{command} -> {tool}")
        if status in (COVERED, PARTIAL) and not tool:
            problems["status_without_tool"].append(command)
    problems["missing_commands"] = sorted(commands - seen)
    return {key: value for key, value in problems.items() if value}


def summarize_reviewed(rows: list[dict[str, Any]]) -> dict[str, dict[str, int]]:
    table: dict[str, dict[str, int]] = {}
    for row in rows:
        domain = str(row["command"]).split(".", 1)[0]
        counts = table.setdefault(domain, {status: 0 for status in REVIEWED_STATUSES})
        counts[str(row["status"])] += 1
    return dict(sorted(table.items()))


def render_reviewed(rows: list[dict[str, Any]], engine_version: str, method: str, gaps: list[str]) -> str:
    summary = summarize_reviewed(rows)
    totals = {status: sum(counts[status] for counts in summary.values()) for status in REVIEWED_STATUSES}
    count = len(rows)

    def cell(text: str) -> str:
        return " ".join(str(text or "").replace("|", "/").split())

    lines = [
        "# Legacy bridge commands vs. Unreal Engine 5.9 toolsets",
        "",
        f"UnrealCLI began as a C++ bridge for Unreal Engine 5.7 with {count} editor commands (its code is at the git tag `v0.2.0`).",
        "This page records, command by command, whether the engine's own toolsets now do the same job.",
        f"Generated by `ucli legacy-coverage --reviewed` from `evals/legacy/coverage_ue59.json`, checked against the tool catalog of engine build `{engine_version}`.",
        "",
        f"**Method.** {method}",
        "",
        "- **covered**: an engine tool performs the same operation on the same kind of object. Parameters differ; it is not a drop-in replacement.",
        "- **partial**: the engine can do it only less directly: a broader tool with extra steps, part of the operation, or a generic tool such as a property setter or a Python script.",
        "- **unique**: nothing in the engine's catalog does this.",
        "",
        f"Of {count} legacy commands: **{totals[COVERED]} covered** ({100 * totals[COVERED] / count:.0f}%), "
        f"**{totals[PARTIAL]} partial** ({100 * totals[PARTIAL] / count:.0f}%), **{totals[UNIQUE]} unique** ({100 * totals[UNIQUE] / count:.0f}%).",
        "",
        "| Legacy area | Commands | Covered | Partial | Unique |",
        "|---|---:|---:|---:|---:|",
    ]
    for domain, counts in summary.items():
        lines.append(f"| {domain} | {sum(counts.values())} | {counts[COVERED]} | {counts[PARTIAL]} | {counts[UNIQUE]} |")
    if gaps:
        lines += ["", "## Where the engine's catalog has gaps", ""]
        lines += [f"- {cell(gap)}" for gap in gaps]
    lines += ["", "## Every command", "", "| Legacy command | Status | Engine tool | Note |", "|---|---|---|---|"]
    for row in sorted(rows, key=lambda item: str(item["command"])):
        tool = str(row.get("engine_tool") or "")
        lines.append(f"| `{row['command']}` | {row['status']} | {('`' + tool + '`') if tool else ''} | {cell(row.get('note', ''))} |")
    return "\n".join(lines) + "\n"
