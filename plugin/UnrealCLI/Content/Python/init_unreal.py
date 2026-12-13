"""Editor startup hook for the UnrealCLI plugin: registers the router toolset.

Only registration happens here. The knowledge graph is built by the first tool call that
needs it, so editor startup does not wait for it.
"""

import unreal

try:
    import unrealcli

    if unrealcli.register():
        unreal.log("UnrealCLI: registered toolset unrealcli.Router")
    else:
        unreal.log_warning("UnrealCLI: the Toolset Registry is not available; the router toolset was not registered")
except Exception as error:  # noqa: BLE001 - a plugin must never break editor startup
    unreal.log_warning(f"UnrealCLI: could not register the router toolset: {error}")
