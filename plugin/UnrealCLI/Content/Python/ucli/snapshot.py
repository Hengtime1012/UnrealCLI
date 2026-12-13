"""Snapshots: the JSON a knowledge graph is built from, and where it comes from.

A snapshot holds the tool catalog (and optionally the project's assets, class hierarchy
and skills). It can be produced three ways:

* by the headless exporter (``ucli.ue.headless``), complete;
* inside a running editor by the UnrealCLI toolset, complete and current;
* from a running editor's MCP server (here), which yields the tool catalog and skills
  but no assets, because the stock toolsets have no bulk asset export.

Its keys: ``toolsets``, ``assets``, ``class_parents`` and ``skills``, and since version 2
``native_classes`` (``{class: {"parent", "path"}}`` for native Actor and ActorComponent
classes) and ``level_actors`` (``{"level", "total", "actors": [{"label", "class", "path",
"package"}]}`` for the level open during the export). ``load`` gives an older snapshot
empty values for the keys it lacks, so it builds as it always did.

Snapshots contain the engine's schema text. They are local build inputs: keep them out
of version control.
"""

from __future__ import annotations

import datetime
import json
import re
from typing import Any

from .mcp.client import McpClient, McpError, UnrealMcp, wait_for_tools

_LISTING_NAME = re.compile(r"^- ([A-Za-z0-9_.\-]+): ", re.MULTILINE)
_DESCRIBE_BATCH = 12
# Parts a snapshot may lack, with what stands in for them: an older exporter did not write
# them, and the catalog-only snapshot below has no project to describe.
OPTIONAL_PARTS: dict[str, Any] = {"assets": [], "class_parents": {}, "native_classes": {}, "level_actors": {}, "skills": {}}


def load(path: str) -> dict[str, Any]:
    with open(path, encoding="utf-8") as handle:
        data = json.load(handle)
    if isinstance(data, list):  # a bare Toolset Registry dump
        data = {"toolsets": data}
    if isinstance(data, dict):
        for key, empty in OPTIONAL_PARTS.items():
            if data.get(key) is None:
                data[key] = type(empty)()
    return data


def toolset_names_from_listing(listing: str) -> list[str]:
    """Candidate toolset names in a ``list_toolsets`` reply (``- Name: description`` lines).

    Descriptions can contain bullet lines of their own, so candidates are verified by
    asking the server to describe them.
    """
    return list(dict.fromkeys(_LISTING_NAME.findall(listing)))


def _describe_reply(text: str) -> dict[str, Any]:
    """A ``describe_toolsets`` reply as JSON; anything else is an ``McpError``."""
    try:
        reply = json.loads(text)
    except ValueError:
        raise McpError(f"describe_toolsets did not return JSON: {text[:120]!r}") from None
    if not isinstance(reply, dict):
        raise McpError(f"describe_toolsets returned a {type(reply).__name__}, not an object")
    return reply


def from_mcp(url: str, timeout: float = 120.0, allow_remote: bool = False) -> dict[str, Any]:
    """Build a catalog-only snapshot from a running editor's MCP server.

    ``allow_remote`` permits a server that is not on this machine (see ``McpClient``).
    """
    wait_for_tools(url, seconds=timeout, allow_remote=allow_remote)  # toolsets register for a while after the server answers
    client = McpClient(url, timeout=timeout, allow_remote=allow_remote)
    try:
        client.initialize()
        unreal = UnrealMcp(client)
        listing = unreal.list_toolsets_text()
        names = toolset_names_from_listing(listing)
        toolsets: list[dict[str, Any]] = []
        for start in range(0, len(names), _DESCRIBE_BATCH):
            reply = _describe_reply(unreal.describe_toolsets_text(names[start:start + _DESCRIBE_BATCH], include_schemas=True))
            found = reply.get("toolsets")
            toolsets.extend(entry for entry in (found.values() if isinstance(found, dict) else ()) if isinstance(entry, dict))
        skills: dict[str, str] = {}
        try:
            result = unreal.call("ToolsetRegistry.AgentSkillToolset", "ListSkills", {})
            payload = result.get("structuredContent")
            listed = payload.get("returnValue") if isinstance(payload, dict) else None
            skills = {str(key): str(value) for key, value in listed.items()} if isinstance(listed, dict) else {}
        except McpError:
            pass
        return {
            "snapshot_version": 1,
            "source": f"mcp {url}",
            "engine_version": str(client.server_info.get("version") or ""),
            "generated_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "toolsets": toolsets,
            "assets": [],
            "class_parents": {},
            "native_classes": {},
            "level_actors": {},
            "skills": skills,
            "listing_chars": len(listing),
        }
    finally:
        client.close()
