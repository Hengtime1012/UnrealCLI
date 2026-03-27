# UnrealCLI MCP Server

Lets any LLM agent (Claude Code, Cursor, etc.) control Unreal Engine through native tool calls instead of reading docs and crafting HTTP payloads.

## The Problem

Without MCP, an LLM has to:
1. Read 600+ lines of CLAUDE.md to understand the API
2. Mentally parse 323 commands and their parameter names
3. Chain 20-30 HTTP calls perfectly for complex systems (weather, AI, characters)
4. Hope that silent failures (empty return values) don't cascade

**Result: LLM gets to ~70% then everything breaks.**

## The Solution

The MCP server gives the LLM **9 typed tools** with descriptions, parameter validation, and structured error responses. Pre-built **recipes** collapse 20-30 step workflows into a single tool call with auto-verification.

```
Before: LLM makes 30 individual calls, step 4 silently fails, steps 5-30 build on nothing
After:  LLM calls unreal_recipe("weather_system"), gets a complete BP with clear success/failure
```

## Setup

### 1. Install

```bash
cd packages/mcp-server
npm install
```

### 2. Configure for Claude Code

The repo includes a `.mcp.json` at the project root — Claude Code picks it up automatically.

Or add to `~/.claude/claude_desktop_config.json` for global access:

```json
{
  "mcpServers": {
    "unreal": {
      "command": "node",
      "args": ["/path/to/UnrealCLI/packages/mcp-server/dist/index.js"]
    }
  }
}
```

### 3. Run Unreal

- Open your project in Unreal Engine 5.7
- Verify Remote Control plugin is enabled (Edit > Plugins > "Web Remote Control")
- UCLIBridge plugin in your project's Plugins folder

## Tools (9)

| Tool | Purpose |
|---|---|
| **`unreal_recipe`** | Execute pre-built multi-step workflows (weather, characters, materials, AI, etc.) |
| **`unreal_call`** | Call any of the 323 bridge commands with error detection |
| **`unreal_engine_call`** | Call any of 11,540+ engine UFUNCTIONs directly |
| **`unreal_read_property`** | Read any property on any UObject |
| **`unreal_write_property`** | Write any property on any UObject |
| **`unreal_verify_asset`** | Confirm an asset exists before building on it |
| **`unreal_discover`** | Find available commands, functions, properties, and assets |
| **`unreal_batch`** | Execute multiple commands in sequence (stops on first failure) |
| **`unreal_editor`** | Editor utilities (focus viewport, set editor preferences, etc.) |

## Recipes (6)

Recipes are the key feature. Each one encapsulates a multi-step workflow that would otherwise require the LLM to perfectly chain 15-35 individual calls.

| Recipe | Steps | What It Creates |
|---|---|---|
| **`weather_system`** | 34 | Blueprint with PostProcess, Fog, 10+ weather variables, preset events, blend functions |
| **`third_person_character`** | 17 | Character BP with SpringArm, Camera, movement variables, input events |
| **`pbr_master_material`** | 15 | PBR material with BaseColor, Metallic, Roughness, Normal, Emissive params wired up |
| **`ai_enemy`** | 11 | Behavior Tree + Blackboard with 8 keys (target, patrol, LOS, combat state, etc.) |
| **`cinematic_sequence`** | 5 | Level Sequence with playback range, frame rate, camera cut track, fade track |
| **`game_hud`** | 10 | Widget Blueprint with health bar, ammo counter, crosshair, score, minimap |

### Using a recipe

```
> Build me a weather system with blendable presets

LLM calls: unreal_recipe(recipeName="weather_system", inputs={packagePath: "/Game/Weather"})

-> 34 steps execute automatically
-> Each asset creation is verified
-> Stops on first failure with clear diagnostics
-> Returns: blueprint path, component names, next steps for wiring logic
```

### Adding custom recipes

Drop a JSON file in `packages/mcp-server/src/recipes/`. Steps use `$input.xxx` for inputs and `$stepAlias.field` for cross-referencing previous step outputs.

## Error Pipeline

The MCP server catches three layers of failure that previously went silent:

1. **HTTP failures** — connection timeouts, 4xx/5xx responses
2. **Silent C++ failures** — empty assetPath or false return values
3. **Structured C++ errors** — if you adopt the `UCLIResponse.h` pattern (included in plugin/)

### Adopting structured errors in C++ (optional, incremental)

```cpp
// Before:  return FString();  // silent failure
// After:   return UCLI_ERROR("Could not load skeleton: %s", *SkeletonPath);
```

See `plugin/UCLIBridge/Source/UCLIBridge/Public/UCLIResponse.h` for the full pattern.

## Tests

```bash
cd packages/mcp-server && npm test
```

10 tests covering interpolation, error propagation, optional steps, output resolution, and property steps.

## Environment Variables

| Variable | Default | Description |
|---|---|---|
| `UE_HOST` | `localhost` | Unreal Engine host |
| `UE_PORT` | `30010` | Remote Control API port |
