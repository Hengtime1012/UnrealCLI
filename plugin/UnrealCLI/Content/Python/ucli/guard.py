"""``ucli guard``: a Claude Code ``PreToolUse`` hook that asks before Unreal tools that change things.

Unreal's MCP server routes every one of its tools through one MCP tool, ``call_tool``. A
client's permission rules see only that name, so allowing it once allows every editor tool,
the ones that delete assets included, and refusing it refuses the harmless reads too. The
guard looks at which tool a ``call_tool`` call is about to run (``toolset_name`` and
``tool_name``) and reads that tool's access mode from the local knowledge graph:

* ``write``, ``execute``, or a tool the index does not know: the answer is ``ask``, so the
  user confirms the call even when ``call_tool`` itself is allowed;
* ``read``: with ``--allow-reads`` the answer is ``allow`` and the call skips the prompt;
  without it the guard says nothing and the usual rules decide.

It never blocks. It never answers ``deny`` and never exits with status 2 (which blocks a
tool call); any failure, a bad event or argument included, ends in exit status 0 and no
output, which leaves the decision to the usual permission rules. In ``bypassPermissions``
mode it stays silent too: whoever chose that mode chose not to be asked. Claude Code still
applies its own deny and ask rules whatever a hook answers. ``UCLI_GUARD=off`` disables it.

Register it for MCP ``call_tool`` calls (``ucli setup --guard`` does this):

    "PreToolUse": [{"matcher": "^mcp__.+__call_tool$",
                    "hooks": [{"type": "command", "command": "<python>", "args": ["-m", "ucli", "guard"]}]}]

The event and the reply follow https://code.claude.com/docs/en/hooks (PreToolUse).
"""

from __future__ import annotations

import json
import os
import re
import sys
from typing import Any, TextIO

# The UnrealCLI plugin's own toolset: these are not in the graph (the index leaves the
# router's own lookup tools out, see graph.build.OWN_META_TOOLS), so their access is known here.
OWN_TOOLSET = "unrealcli.Router"
OWN_ACCESS = {"route": "read", "find_tools": "read", "where_used": "read", "depends_on": "read", "refresh": "write"}
CHANGING = ("write", "execute")
_PRINTABLE = re.compile(r"^[A-Za-z0-9_.\-]{1,160}$")


def _read_event(stdin: TextIO) -> str:
    """The event as text, read as UTF-8 whatever the console code page (see hook._read_event)."""
    raw = getattr(stdin, "buffer", None)
    if raw is None:
        return stdin.read()
    return raw.read().decode("utf-8-sig", errors="replace")


def _reply(decision: str, reason: str) -> dict[str, Any]:
    return {"hookSpecificOutput": {"hookEventName": "PreToolUse", "permissionDecision": decision, "permissionDecisionReason": reason}}


def tool_access(db_path: str, toolset: str, tool: str) -> tuple[str, str]:
    """``(access, index note)`` of a tool: ``read``, ``write``, ``execute``, or ``""`` when unknown."""
    if not os.path.isfile(db_path):
        return "", f"there is no UnrealCLI index at {db_path}"
    from .graph.store import Graph

    with Graph(db_path, readonly=True) as graph:
        node = graph.node("tool", f"{toolset}.{tool}")
        built = str(graph.get_meta("generated_at") or "")
    access = str(node.data.get("access") or "").lower() if node is not None else ""
    if not access and toolset == OWN_TOOLSET:
        access = OWN_ACCESS.get(tool, "")
    note = f"the UnrealCLI index (built {built[:16].replace('T', ' ')})" if built else "the UnrealCLI index"
    return access, note


def decide(event: Any, db_path: str | None = None, allow_reads: bool = False) -> dict[str, Any] | None:
    """The hook's reply for one ``PreToolUse`` event, or None to leave the decision to the usual rules."""
    if os.environ.get("UCLI_GUARD", "").lower() in ("off", "0", "false"):
        return None
    if not isinstance(event, dict) or event.get("hook_event_name") not in (None, "PreToolUse"):
        return None
    if event.get("permission_mode") == "bypassPermissions":
        return None
    tool_input = event.get("tool_input")
    if not isinstance(tool_input, dict):
        return None
    toolset, tool = tool_input.get("toolset_name"), tool_input.get("tool_name")
    if not (isinstance(toolset, str) and isinstance(tool, str) and toolset and tool):
        return None  # not shaped like Unreal's call_tool: not ours to judge
    from .paths import default_db_path

    cwd = event.get("cwd")
    path = default_db_path(db_path, start=cwd if isinstance(cwd, str) and os.path.isdir(cwd) else None)
    access, source = tool_access(path, toolset, tool)
    # The names come from the model's arguments: printed only when they look like names.
    name = f"{toolset}.{tool}" if _PRINTABLE.match(toolset) and _PRINTABLE.match(tool) else "This Unreal tool"
    if access == "read":
        return _reply("allow", f"UnrealCLI guard: {name} only reads, according to {source}.") if allow_reads else None
    if access in CHANGING:
        return _reply("ask", f"UnrealCLI guard: {name} is marked {access} in {source}: it can change the project.")
    return _reply("ask", f"UnrealCLI guard: {name} is not in {source}, so it is not known whether it changes the project.")


def run_guard(stdin: TextIO, stdout: TextIO, db_path: str | None = None, allow_reads: bool = False) -> int:
    """Read one event from ``stdin`` and print the reply, if any. Always returns 0."""
    try:
        reply = decide(json.loads(_read_event(stdin)), db_path, allow_reads)
        if reply is not None:
            stdout.write(json.dumps(reply))
            stdout.flush()
    except Exception:  # noqa: BLE001 - a failure must leave the decision to the usual rules
        return 0
    return 0


def _option(argv: list[str], name: str) -> str | None:
    """The value of ``name value`` or ``name=value``, read without argparse (which exits 2 on a bad argument)."""
    for index, item in enumerate(argv):
        if item == name and index + 1 < len(argv):
            return argv[index + 1]
        if item.startswith(name + "="):
            return item[len(name) + 1:]
    return None


def guard_main(argv: list[str]) -> int:
    """``ucli guard [--db PATH] [--allow-reads]``: exit 0 and print nothing but the hook's JSON."""
    try:
        if sys.stdin is None or sys.stdin.isatty():
            print("ucli guard reads a Claude Code PreToolUse event (JSON) on stdin and prints the hook's reply. "
                  "Options: --db <graph>, --allow-reads. Guide: https://github.com/Hengtime1012/UnrealCLI/blob/main/docs/clients.md", file=sys.stderr)
            return 0
        return run_guard(sys.stdin, sys.stdout, db_path=_option(argv, "--db"), allow_reads="--allow-reads" in argv)
    except BaseException:  # noqa: BLE001 - never block a tool call, whatever happened
        return 0
