"""Measure what the engine's own discovery tools return, from a running editor.

The cost comparison needs the real size of every discovery payload: the ``list_toolsets``
listing, each ``describe_toolsets`` reply and each ``describe_tools`` reply. This module
asks a live MCP server for all of them and stores only their sizes in characters.

Sizes are measurements, not engine text, so the resulting file can be published with the
results it supports. The payloads themselves are never written.
"""

from __future__ import annotations

import datetime
import json
from typing import Any

from ..mcp.client import McpClient, UnrealMcp, wait_for_tools
from ..snapshot import toolset_names_from_listing

OWN_PREFIX = "unrealcli."


def capture_payload_sizes(url: str, exclude_prefix: str = OWN_PREFIX, progress: Any = None) -> dict[str, Any]:
    """Sizes of ``tools/list``, ``list_toolsets``, every ``describe_toolsets`` and ``describe_tools`` reply."""
    wait_for_tools(url)
    client = McpClient(url, timeout=180)
    client.initialize()
    try:
        unreal = UnrealMcp(client)
        tools_list = client.list_tools()
        listing = unreal.list_toolsets_text()
        names = toolset_names_from_listing(listing)

        # Leave this project's own toolset out, so the baseline is the stock editor.
        own_lines = [line for line in listing.split("\n- ") if line.lstrip("- ").startswith(exclude_prefix)] if exclude_prefix else []
        listing_chars = len(listing) - sum(len(line) + 3 for line in own_lines)

        toolsets: dict[str, dict[str, Any]] = {}
        tools: dict[str, int] = {}
        for index, name in enumerate(names):
            if exclude_prefix and name.startswith(exclude_prefix):
                continue
            plain = unreal.describe_toolsets_text([name], include_schemas=False)
            reply = json.loads(plain)
            entry = (reply.get("toolsets") or {}).get(name)
            if not isinstance(entry, dict):
                continue  # a bullet line inside a description, not a toolset
            tool_names = [str(tool.get("name")) for tool in entry.get("tools") or [] if tool.get("name")]
            toolsets[name] = {"describe_chars": len(plain), "tools": len(tool_names)}
            for tool_name in tool_names:
                tools[tool_name] = len(unreal.describe_tools_text([tool_name]))
            if progress:
                progress(index + 1, len(names), name)
        return {
            "measured_at": datetime.datetime.now(datetime.timezone.utc).isoformat(timespec="seconds"),
            "server": client.server_info,
            "protocol": client.negotiated_protocol,
            "tools_list_chars": len(json.dumps(tools_list, separators=(",", ":"))),
            "tools_list_count": len(tools_list),
            "list_toolsets_chars": listing_chars,
            "toolsets": toolsets,
            "describe_tools_chars": tools,
        }
    finally:
        client.close()
