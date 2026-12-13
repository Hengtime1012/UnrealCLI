"""The tool catalog: every toolset and tool a provider exposes, in one normalized shape.

Sources that can be loaded:

* Unreal Engine 5.9's Toolset Registry, either from
  ``unreal.ToolsetRegistry.get_all_toolset_json_schemas()`` (a JSON list) or from the MCP
  server's ``describe_toolsets`` replies (``{"toolsets": {...}}``).
* The legacy UnrealCLI bridge registry (``generated-registry.json``), kept so the old
  commands can be compared with what the engine now ships.

The catalog holds the engine's own schema text, which is Epic's licensed material. It is
generated on each user's machine from their own engine install and is never committed.
"""

from __future__ import annotations

import json
from dataclasses import dataclass, field
from typing import Any, Iterable

PROVIDER_UNREAL = "unreal-mcp"
PROVIDER_LEGACY = "ucli-bridge"

ACCESS_READ = "read"
ACCESS_WRITE = "write"
ACCESS_EXECUTE = "execute"


def minified(obj: Any) -> str:
    return json.dumps(obj, separators=(",", ":"), ensure_ascii=False)


@dataclass
class Tool:
    """One callable tool."""

    name: str  # fully qualified: "<toolset>.<short name>"
    toolset: str
    short_name: str
    description: str = ""
    input_schema: dict[str, Any] = field(default_factory=dict)
    output_schema: dict[str, Any] | None = None
    access: str = ACCESS_EXECUTE
    provider: str = PROVIDER_UNREAL

    @property
    def descriptor(self) -> dict[str, Any]:
        """The JSON descriptor a client would receive for this tool."""
        out: dict[str, Any] = {"name": self.name, "description": self.description, "inputSchema": self.input_schema}
        if self.output_schema is not None:
            out["outputSchema"] = self.output_schema
        out["annotations"] = {"accessMode": self.access}
        return out

    @property
    def definition(self) -> dict[str, Any]:
        """What a model-facing tool definition carries: name, description and input schema.

        Output schemas are not part of a tool definition sent to a model, so they are
        left out when sizing "register every tool up front".
        """
        return {"name": self.name, "description": self.description, "input_schema": self.input_schema}

    @property
    def call_chars(self) -> int:
        """Size of the model-facing definition (no output schema)."""
        return len(minified(self.definition))

    @property
    def describe_chars(self) -> int:
        """Size of the full descriptor, as ``describe_tools`` returns it (output schema included)."""
        return len(minified(self.descriptor))

    @property
    def equivalence_key(self) -> str:
        """Tools with the same short name, description and input schema are clones.

        Some engine toolsets expose the same functions twice (a subsystem and a toolset
        wrapper). Clones should not take two slots in a pack or split a gold label.
        """
        return minified([self.short_name, " ".join(self.description.split()), self.input_schema])

    @property
    def params(self) -> dict[str, dict[str, Any]]:
        # Schemas come from whatever plugins are installed: read them defensively.
        properties = self.input_schema.get("properties") if isinstance(self.input_schema, dict) else None
        return dict(properties) if isinstance(properties, dict) else {}

    @property
    def required(self) -> list[str]:
        required = self.input_schema.get("required") if isinstance(self.input_schema, dict) else None
        return [name for name in required if isinstance(name, str)] if isinstance(required, list) else []


@dataclass
class Toolset:
    name: str
    description: str = ""
    version: str = ""
    provider: str = PROVIDER_UNREAL
    tools: list[Tool] = field(default_factory=list)

    @property
    def listing_line(self) -> str:
        """How the toolset appears in a name + description catalog listing."""
        return f"- {self.name}: {self.description}"


class Catalog:
    """All toolsets and tools, addressable by name."""

    def __init__(self, toolsets: Iterable[Toolset] = ()) -> None:
        self.toolsets: dict[str, Toolset] = {}
        self.tools: dict[str, Tool] = {}
        for toolset in toolsets:
            self.add(toolset)

    def add(self, toolset: Toolset) -> None:
        self.toolsets[toolset.name] = toolset
        for tool in toolset.tools:
            self.tools[tool.name] = tool

    def __len__(self) -> int:
        return len(self.tools)

    def tool(self, name: str) -> Tool:
        return self.tools[name]

    def resolve(self, name: str) -> Tool | None:
        """Find a tool by full name, or by an unambiguous ``Toolset.Tool`` / ``Tool`` suffix."""
        if name in self.tools:
            return self.tools[name]
        matches = [tool for full, tool in self.tools.items() if full.endswith("." + name)]
        return matches[0] if len(matches) == 1 else None

    # -- loaders -----------------------------------------------------------------------

    @classmethod
    def from_unreal(cls, data: Any) -> "Catalog":
        """Build from the Toolset Registry's JSON (a string, a list, or ``{"toolsets": ...}``)."""
        if isinstance(data, (str, bytes)):
            data = json.loads(data)
        if isinstance(data, dict):
            data = list((data.get("toolsets") or data).values())
        catalog = cls()
        for entry in data or []:
            if not isinstance(entry, dict) or not entry.get("name"):
                continue
            catalog.add(_toolset_from_unreal(entry))
        return catalog

    @classmethod
    def from_legacy_registry(cls, data: Any) -> "Catalog":
        """Build from the UE 5.7 bridge's ``generated-registry.json`` (``domain.action`` keys)."""
        if isinstance(data, (str, bytes)):
            data = json.loads(data)
        by_domain: dict[str, Toolset] = {}
        for key, entry in (data or {}).items():
            domain, _, action = key.partition(".")
            toolset = by_domain.setdefault(
                domain, Toolset(name=f"legacy.{domain}", description=f"Legacy UCLIBridge {domain} commands.", provider=PROVIDER_LEGACY)
            )
            entry = entry if isinstance(entry, dict) else {}
            properties: dict[str, Any] = {}
            params = entry.get("params") or {}
            # The registry stores params as {name: {remoteName, type}}; tolerate a list too.
            items = params.items() if isinstance(params, dict) else [(p.get("name"), p) for p in params if isinstance(p, dict)]
            for param_name, param in items:
                if not param_name or not isinstance(param, dict):
                    continue
                properties[str(param_name)] = {"type": _legacy_type(str(param.get("type", "")))}
            toolset.tools.append(
                Tool(
                    name=f"legacy.{key}",
                    toolset=toolset.name,
                    short_name=action,
                    # The legacy registry has no prose, so the action name is the description.
                    description=str(entry.get("description") or action.replace("_", " ")),
                    input_schema={"type": "object", "properties": properties, "required": list(properties)},
                    access=ACCESS_READ if action.startswith(("list_", "get_", "find_", "is_", "can_", "describe_")) else ACCESS_WRITE,
                    provider=PROVIDER_LEGACY,
                )
            )
        return cls(by_domain.values())

    def to_unreal_json(self) -> list[dict[str, Any]]:
        """Serialize back to the Toolset Registry's list shape (used for snapshots and tests)."""
        return [
            {
                "name": toolset.name,
                "version": toolset.version,
                "description": toolset.description,
                "tools": [tool.descriptor for tool in toolset.tools],
            }
            for toolset in self.toolsets.values()
        ]


def _toolset_from_unreal(entry: dict[str, Any]) -> Toolset:
    name = str(entry["name"])
    toolset = Toolset(name=name, description=str(entry.get("description") or ""), version=str(entry.get("version") or ""))
    for raw in entry.get("tools") or []:
        if not isinstance(raw, dict) or not raw.get("name"):
            continue
        full = str(raw["name"])
        short = full[len(name) + 1:] if full.startswith(name + ".") else full.rsplit(".", 1)[-1]
        if not full.startswith(name + "."):
            full = f"{name}.{short}"
        annotations = raw.get("annotations") or {}
        toolset.tools.append(
            Tool(
                name=full,
                toolset=name,
                short_name=short,
                description=str(raw.get("description") or ""),
                input_schema=raw.get("inputSchema") or {"type": "object", "properties": {}},
                output_schema=raw.get("outputSchema"),
                access=str(annotations.get("accessMode") or ACCESS_EXECUTE).lower(),
            )
        )
    return toolset


def _legacy_type(type_name: str) -> str:
    lowered = type_name.lower()
    if lowered in ("bool", "boolean"):
        return "boolean"
    if lowered in ("int32", "int64", "int", "uint8", "integer"):
        return "integer"
    if lowered in ("float", "double", "number"):
        return "number"
    return "string"
