# UnrealCLI

Programmatic control over Unreal Engine 5.7 from any language, any AI, or any automation tool.

**323 bridge commands** across 24 domains + **11,540 engine functions** callable directly — all through HTTP.

## How It Works

UnrealCLI has two parts:

1. **C++ Plugin** (`plugin/UCLIBridge/`) — 323 UFUNCTIONs that wrap complex editor operations into single calls
2. **MCP Server** (`mcp-server/`) — 9 tools that let LLMs control Unreal through the MCP protocol

Both talk to Unreal's built-in Remote Control API (HTTP on port 30010). Everything else — 11,540+ engine UFUNCTIONs — is callable directly without any bridge code.

```
LLM (Claude, etc.)             Your Code (any language)
    |  MCP protocol                 |  HTTP
    v                               v
MCP Server (9 tools)         PUT localhost:30010/remote/object/call
    |                               |
    |  HTTP                         |
    v                               v
Unreal Engine 5.7
    +-- Remote Control Plugin (built-in, port 30010)
    +-- UCLIBridge Plugin (323 custom commands)
    +-- Engine UFUNCTIONs (11,540+ callable for free)
```

## Quick Start

### 1. Install the plugin

Copy `plugin/UCLIBridge/` into your Unreal project's `Plugins/` folder:

```bash
cp -r plugin/UCLIBridge /path/to/YourProject/Plugins/
```

### 2. Compile and launch Unreal

### 3. Verify the plugin is loaded

```bash
curl -X PUT http://localhost:30010/remote/object/call \
  -H "Content-Type: application/json" \
  -d '{"objectPath":"/Script/UCLIBridge.Default__UCLIBridgeLibrary","functionName":"GetVersion","parameters":{}}'

# Response: {"ReturnValue":"{\"ok\":true,\"value\":\"1.0.0\"}"}
```

### 4. (For LLM use) Start the MCP server

```bash
cd mcp-server && npm install && npm run dev
```

Or add to your Claude Code `.mcp.json`:
```json
{
  "mcpServers": {
    "unreal": {
      "command": "npx",
      "args": ["tsx", "mcp-server/src/index.ts"],
      "env": { "UE_HOST": "localhost", "UE_PORT": "30010" }
    }
  }
}
```

## MCP Tools (for LLM agents)

The MCP server exposes 9 tools — the LLM never sees object paths or HTTP payloads:

| Tool | Purpose |
|---|---|
| `unreal_call` | Call any of 323 bridge commands by domain + action |
| `unreal_engine_call` | Call any of 11,540+ engine UFUNCTIONs directly |
| `unreal_read_property` | Read any UObject property |
| `unreal_write_property` | Write any UObject property |
| `unreal_verify_asset` | Confirm an asset exists and return its class |
| `unreal_discover` | Explore domains, commands, properties, search assets |
| `unreal_batch` | Execute N commands sequentially with stop-on-failure |
| `unreal_recipe` | Execute pre-built multi-step workflows |
| `unreal_editor` | Editor utilities (focus viewport, set editor preferences, etc.) |

### Pre-built Recipes

| Recipe | Steps | What it builds |
|---|---|---|
| `weather_system` | 34 | PostProcess BP with fog, weather variables, blending |
| `third_person_character` | 17 | Character with SpringArm, Camera, movement vars |
| `pbr_master_material` | 15 | Material with BaseColor, Metallic, Roughness, Normal, Emissive |
| `ai_enemy` | 11 | Behavior Tree + Blackboard with 8 keys |
| `cinematic_sequence` | 5 | Level Sequence with camera cuts, fade track |
| `game_hud` | 10 | Widget BP with health bar, ammo, crosshair, score, minimap |

New recipes are JSON files dropped into `mcp-server/src/recipes/` — no code changes needed.

### Structured Error Responses

Every bridge function returns a JSON envelope with actionable recovery hints:
```json
{"ok": true, "value": "/Game/Anim/AM_Attack.AM_Attack"}

{"ok": false,
 "error": "Could not load skeleton at /Game/Bad/Path",
 "hint": "Use FindAssets with ClassFilter=Skeleton to find valid paths"}
```

## HTTP API (for any language)

No SDK required. Just HTTP.

### Call a bridge command

```bash
curl -X PUT http://localhost:30010/remote/object/call \
  -H "Content-Type: application/json" \
  -d '{
    "objectPath": "/Script/UCLIBridge.Default__UCLIBlueprintLibrary",
    "functionName": "CreateBlueprint",
    "parameters": {
      "PackagePath": "/Game/Blueprints",
      "Name": "BP_Enemy",
      "ParentClass": "Character"
    }
  }'
```

### Call engine functions directly (no bridge)

```bash
curl -X PUT http://localhost:30010/remote/object/call \
  -H "Content-Type: application/json" \
  -d '{
    "objectPath": "/Script/Engine.Default__KismetMathLibrary",
    "functionName": "RandomIntegerInRange",
    "parameters": {"Min":1,"Max":100}
  }'
```

### Read/write properties

```bash
# Write
curl -X PUT http://localhost:30010/remote/object/property \
  -H "Content-Type: application/json" \
  -d '{
    "objectPath": "/Game/Characters/BP_Player.Default__BP_Player_C:SpringArm",
    "propertyName": "TargetArmLength",
    "propertyValue": 300,
    "access": "WRITE_ACCESS"
  }'

# Read
curl -X PUT http://localhost:30010/remote/object/property \
  -H "Content-Type: application/json" \
  -d '{
    "objectPath": "/Game/Characters/BP_Player.Default__BP_Player_C:SpringArm",
    "propertyName": "TargetArmLength",
    "access": "READ_ACCESS"
  }'
```

### Python example

```python
import requests

UE_URL = "http://localhost:30010/remote/object/call"

def ue_call(object_path, function_name, **params):
    r = requests.put(UE_URL, json={
        "objectPath": object_path,
        "functionName": function_name,
        "parameters": params
    })
    return r.json().get("ReturnValue")

bp = ue_call(
    "/Script/UCLIBridge.Default__UCLIBlueprintLibrary",
    "CreateBlueprint",
    PackagePath="/Game/Test", Name="BP_PyTest", ParentClass="Actor"
)
print(f"Created: {bp}")
```

## All 24 Domains (323 commands)

| Domain | Library | Funcs | What It Does |
|---|---|---|---|
| **animation** | UCLIAnimationLibrary | 53 | Montages, blend spaces, AnimBPs, notifies, curves, PoseSearch |
| **blueprint** | UCLIBlueprintLibrary | 41 | Create BPs, variables, functions, events, nodes, compile, enums, structs |
| **level** | UCLILevelLibrary | 33 | Create/open/save levels, actors, components, streaming, world settings |
| **sequencer** | UCLISequencerLibrary | 24 | Sequences, tracks, keyframes, camera cuts, interpolation |
| **material** | UCLIMaterialLibrary | 19 | Materials, parameters, expressions, connections, instances |
| **umg** | UCLIWidgetLibrary | 18 | Widget BPs, UI elements, text, buttons, layout |
| **niagara** | UCLINiagaraLibrary | 14 | Particle systems, emitters, properties |
| **physics** | UCLIPhysicsLibrary | 12 | Physics assets, bodies, shapes, constraints |
| **ai** | UCLIAILibrary | 11 | Behavior trees, blackboards, EQS |
| **health** | UCLIBridgeLibrary | 10 | Version, discovery, audit |
| **asset** | UCLIAssetLibrary | 10 | Find/delete/rename/duplicate/import/export assets |
| **landscape** | UCLILandscapeLibrary | 8 | Landscapes, heightmaps, grass types |
| **controlrig** | UCLIControlRigLibrary | 8 | Control rigs, controls, bones |
| **audio** | UCLIAudioLibrary | 7 | MetaSounds, SoundCues, attenuation, mix |
| **pcg** | UCLIPCGLibrary | 7 | PCG graphs, volumes, execution |
| **staticmesh** | UCLIStaticMeshLibrary | 6 | Nanite, collision, LODs, materials |
| **skeletalmesh** | UCLISkeletalMeshLibrary | 6 | Sockets, virtual bones |
| **foliage** | UCLIFoliageLibrary | 6 | Foliage types, painting, density |
| **chaos** | UCLIChaosLibrary | 6 | Geometry collections, destruction |
| **water** | UCLIWaterLibrary | 5 | Water bodies (lake/river/ocean) |
| **render** | UCLIRenderLibrary | 5 | Movie render configs |
| **data** | UCLIDataLibrary | 5 | Data tables, CSV import |
| **chooser** | UCLIChooserTableLibrary | 5 | Chooser tables |
| **sourcecontrol** | UCLISourceControlLibrary | 4 | Checkout, revert, status |

## Blueprint SCS Component Paths

When you add a component via `AddComponent`, set defaults on the Blueprint CDO:
```
/Game/<Path>/<BPName>.Default__<BPName>_C:<ComponentName>
```
Note the **COLON** before the component name. Attach components via `AttachParent` property.

## Common Property Names

| Component | Properties |
|---|---|
| **SpringArmComponent** | TargetArmLength, bEnableCameraLag, CameraLagSpeed, SocketOffset |
| **SkeletalMeshComponent** | SkeletalMeshAsset, AnimClass, bPauseAnims |
| **StaticMeshComponent** | StaticMesh, OverrideMaterials |
| **BoxComponent** | BoxExtent, bGenerateOverlapEvents |
| **SphereComponent** | SphereRadius, bGenerateOverlapEvents |
| **SceneComponent** | RelativeLocation, RelativeRotation, RelativeScale3D, Mobility |
| **CharacterMovement** | MaxWalkSpeed, JumpZVelocity, GravityScale |
| **Actor** | Tags, bHidden, bCanBeDamaged |

## Extending

1. Write a `static UFUNCTION(BlueprintCallable)` in the C++ plugin
2. Use `UCLI_OK(value)` / `UCLI_FAIL("error").Hint("recovery hint")` for returns
3. Compile
4. Call `GenerateRegistry()` in Unreal to auto-update `generated-registry.json`
5. Done — the MCP server picks up new commands automatically

## Requirements

- Unreal Engine 5.7
- Remote Control API plugin enabled (Edit > Plugins > "Web Remote Control")
- Node.js 18+ (for MCP server)

## License

MIT
