"""UnrealCLI: a decision engine and knowledge graph in front of Unreal Engine's MCP tools.

The package is standard-library only, so the same code runs inside the Unreal editor's
embedded Python (as a native toolset), from a prompt hook, and from the command line.

Pipeline::

    request -> decision engine -> knowledge graph -> context pack -> LLM

* ``ucli.decision`` works out what is being asked, without spending model tokens.
* ``ucli.graph`` stores where things live: tools, classes, assets and how they connect.
* ``ucli.pack`` hands the model only the handful of tool signatures and facts it needs.
"""

__version__ = "0.3.0"
