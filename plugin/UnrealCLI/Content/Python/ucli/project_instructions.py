"""The project instruction that tells an MCP client to call the router first.

Unreal's MCP server sends a project's instructions to every client when it connects
(``Config/DefaultGame.ini``, section ``INSTRUCTIONS_SECTION``, key ``Instructions``).
``ucli setup`` writes this sentence there, and the end-to-end pilot runs its "route" arm
with exactly this text, so what is measured is what a user gets.

The sentence has no curly braces: Unreal's config reader drops them from a value, so a
sentence written with them reaches clients without them. This is the text the editors of
the held-out run served.
"""

INSTRUCTIONS_SECTION = "[/Script/ModelContextProtocol.ModelContextProtocolProjectSettings]"
ROUTE_INSTRUCTIONS = (
    'For any Unreal editor task, first call call_tool with toolset_name "unrealcli.Router", tool_name "route" and the '
    "user's request. It returns the tools to use with their signatures and the assets and actors the request names. If "
    'something is missing, call its "find_tools" with arguments "query": "<2-5 keywords>" before list_toolsets, which is a '
    "very long list."
)
