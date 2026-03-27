# UnrealCLI

Programmatic control of Unreal Engine 5.7 via an MCP server and a custom C++ bridge plugin (UCLIBridge).

## Architecture

```
LLM (Claude, etc.)
  │  MCP protocol (stdio)
  ▼
MCP Server (Node.js/TypeScript)
  ├─ 9 tools (unreal_call, unreal_recipe, unreal_discover, unreal_editor, etc.)
  ├─ recipe engine (multi-step workflows from JSON)
  ├─ generated-registry.json (323 command definitions, auto-generated from C++)
  └─ HTTP transport → PUT /remote/object/call on port 30010
        │
        ▼
Unreal Engine 5.7
  ├─ Remote Control Plugin (built-in, port 30010)
  ├─ UCLIBridge Plugin (our C++ plugin, 323 UFUNCTIONs)
  └─ 11,540+ engine UFUNCTIONs callable directly
```

## Repo Structure

```
UnrealCLI/
├── plugin/UCLIBridge/          ← C++ plugin (the real work)
│   └── Source/UCLIBridge/
│       ├── Public/
│       │   ├── UCLIResponse.h  ← Structured {ok, value, error, hint} returns
│       │   └── ...Library.h    ← One header per domain (24 domains)
│       └── Private/
│           └── ...Library.cpp  ← Implementations
├── mcp-server/                 ← MCP server (what the LLM sees)
│   ├── src/
│   │   ├── index.ts            ← 9 tools, transport, registry loader
│   │   ├── recipe-engine.ts    ← Multi-step workflow executor
│   │   └── recipes/            ← 6 JSON recipe files
│   ├── tests/
│   ├── package.json
│   └── tsconfig.json
├── generated-registry.json     ← Auto-generated from C++ (323 commands)
├── available_functions.json    ← 11,540 engine UFUNCTIONs
├── .mcp.json                   ← Claude Code auto-discovers this
└── CLAUDE.md
```

## MCP Tools (9 total)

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
| `unreal_editor` | Check UE status, shutdown for recompilation, launch, restart |

## Three Command Surfaces

UnrealCLI exposes three distinct command surfaces, each serving a different purpose:

### 1. Bridge Commands (323 via `unreal_call`)
Custom UFUNCTIONs in the UCLIBridge C++ plugin. These are the primary building tools — asset creation, blueprint manipulation, material setup, AI configuration, etc. Organized into 24 domains. Discovered via `unreal_discover`.

### 2. Health & Lifecycle Commands (subset of bridge)
A subset of bridge commands focused on plugin management, not asset building:
- **Introspection:** `health.get_version`, `health.is_plugin_loaded`, `health.describe_object`, `health.list_functions_on_object`, `health.can_execute`, `health.audit_editor_capabilities`
- **Transaction control:** `health.begin_transaction`, `health.end_transaction`
- **Editor lifecycle:** `health.suppress_dialogs`, `health.request_editor_close`
- **Discovery:** `health.list_all_commands`, `health.dump_all_callable_functions`

These are used by the MCP server internally (transactions, health checks) and by LLMs for orchestration.

### 3. Direct Engine Calls (11,540+ via `unreal_engine_call`)
Any UFUNCTION on any UObject in the running Unreal Engine — bypasses the bridge entirely. Use for:
- Functions not yet wrapped by the bridge (e.g., `EditorActorSubsystem::SpawnActorFromClass`)
- Reading engine state (e.g., `GetAllLevelActors`, `GetSelectedAssetData`)
- One-off operations where a bridge command doesn't exist

Common object paths: `/Script/Engine.Default__GameplayStatics`, `/Script/UnrealEd.Default__EditorActorSubsystem`, etc.

## Recipes (pre-built workflows)

| Recipe | Steps | What it builds |
|---|---|---|
| `weather_system` | 34 | PostProcess BP with fog, weather variables, blending |
| `third_person_character` | 17 | Character with SpringArm, Camera, movement vars |
| `pbr_master_material` | 15 | Material with BaseColor, Metallic, Roughness, Normal, Emissive |
| `ai_enemy` | 11 | Behavior Tree + Blackboard with 8 keys |
| `cinematic_sequence` | 5 | Level Sequence with camera cuts, fade track |
| `game_hud` | 10 | Widget BP with health bar, ammo, crosshair, score, minimap |

Recipes use `$input.paramName` and `$stepAlias.field` interpolation. New recipes are JSON files dropped into `mcp-server/src/recipes/`.

## Structured Error Responses

Every bridge function returns a JSON envelope:
```json
// Success
{"ok": true, "value": "/Game/Anim/AM_Attack.AM_Attack"}

// Failure
{"ok": false, "error": "Could not load skeleton at /Game/Bad/Path",
 "hint": "Use FindAssets with ClassFilter=Skeleton to find valid paths"}
```

The `hint` field tells the LLM what to try next on failure — eliminates cascading failure problems.

## Direct Property Access (Read/Write on Any Object)

Beyond calling functions, you can read/write **any property** on any UObject via the Remote Control property endpoint. This is how you configure components, set default values, assign assets, etc.

### Write a property
```bash
curl -X PUT http://localhost:30010/remote/object/property \
  -H "Content-Type: application/json" \
  -d '{
    "objectPath": "<ActorOrComponentPath>",
    "propertyName": "<PropertyName>",
    "propertyValue": { ... },
    "access": "WRITE_ACCESS"
  }'
```

### Read a property
```bash
curl -X PUT http://localhost:30010/remote/object/property \
  -H "Content-Type: application/json" \
  -d '{
    "objectPath": "<ActorOrComponentPath>",
    "propertyName": "<PropertyName>",
    "access": "READ_ACCESS"
  }'
```

### Common examples

**Set SpringArm arm length and camera lag:**
```js
// After adding a SpringArm component via AddComponent
await transport.setProperty({
  objectPath: "/Game/MyLevel.MyLevel:PersistentLevel.BP_Player_1.SpringArm",
  propertyName: "TargetArmLength",
  propertyValue: 300
});
await transport.setProperty({
  objectPath: "/Game/MyLevel.MyLevel:PersistentLevel.BP_Player_1.SpringArm",
  propertyName: "bEnableCameraLag",
  propertyValue: true
});
```

**Assign a SkeletalMesh to a component:**
```js
await transport.setProperty({
  objectPath: "/Game/MyLevel.MyLevel:PersistentLevel.BP_Player_1.SkeletalMeshComponent0",
  propertyName: "SkeletalMeshAsset",
  propertyValue: "/Game/Characters/Meshes/SK_Mannequin"
});
```

**Assign an AnimBlueprint to a skeletal mesh component:**
```js
await transport.setProperty({
  objectPath: "/Game/MyLevel.MyLevel:PersistentLevel.BP_Player_1.SkeletalMeshComponent0",
  propertyName: "AnimClass",
  propertyValue: "/Game/Characters/ABP_Player.ABP_Player_C"
});
```

**IMPORTANT — Blueprint SCS Component Template Paths:**
When you add a component via `AddComponent` (which adds to the Blueprint's Simple Construction Script), the component template is accessible at:
```
/Game/<Path>/<BPName>.Default__<BPName>_C:<ComponentName>
```
Note the COLON `:` before the component name, not a dot.

Examples after `AddComponent(blueprintPath, "SpringArmComponent", "SpringArm")`:
```js
objectPath: "/Game/Characters/BP_Player.Default__BP_Player_C:SpringArm"
objectPath: "/Game/Characters/BP_Player.Default__BP_Player_C:Camera"
objectPath: "/Game/Characters/BP_Player.Default__BP_Player_C:CharacterMesh"
```

**Attaching components to each other** (e.g. Camera to SpringArm):
```js
await transport.setProperty({
  objectPath: "/Game/Characters/BP_Player.Default__BP_Player_C:Camera",
  propertyName: "AttachParent",
  propertyValue: "/Game/Characters/BP_Player.Default__BP_Player_C:SpringArm"
});
```

### Finding property names
Use `unreal_discover` with `describeProperties: true` or check UE documentation. Common property names:
- **SpringArmComponent:** TargetArmLength, bEnableCameraLag, CameraLagSpeed, SocketOffset
- **SkeletalMeshComponent:** SkeletalMeshAsset, AnimClass, bPauseAnims
- **StaticMeshComponent:** StaticMesh, OverrideMaterials
- **BoxComponent/SphereComponent:** BoxExtent, SphereRadius, bGenerateOverlapEvents
- **SceneComponent:** RelativeLocation, RelativeRotation, RelativeScale3D, Mobility
- **Actor:** Tags, bHidden, bCanBeDamaged

## Reading & Querying (Inspecting Current State)

### What is the user looking at / selecting?

```js
// Via unreal_engine_call:
// Get selected actors
objectPath: '/Script/UnrealEd.Default__EditorActorSubsystem'
functionName: 'GetSelectedLevelActors'

// Get all actors in level
objectPath: '/Script/UnrealEd.Default__EditorActorSubsystem'
functionName: 'GetAllLevelActors'

// Get selected assets in content browser
objectPath: '/Script/Blutility.Default__EditorUtilityLibrary'
functionName: 'GetSelectedAssetData'
```

### Find assets in the project

```js
// Via unreal_discover with searchQuery/classFilter:
unreal_discover({ searchQuery: 'Enemy', classFilter: 'Blueprint' })
unreal_discover({ classFilter: 'AnimSequence' })
unreal_discover({ classFilter: 'SkeletalMesh' })
```

### Discover what an object can do

```js
// Via unreal_discover with objectPath:
unreal_discover({ objectPath: '/Script/Engine.Character' })
// Returns 176 callable functions

unreal_discover({ objectPath: '/Script/Engine.SpringArmComponent', describeProperties: true })
// Returns 41 properties
```

## 24 Bridge Domains (323 commands)

| Domain | Functions | Key Actions |
|---|---|---|
| **animation** | 53 | CreateAnimMontage, montage sections/slots/notifies, CreateBlendSpace, blend space samples, CreateAnimBlueprintAsset, AnimBP states/transitions, curves, PoseSearch |
| **blueprint** | 41 | CreateBlueprint, AddVariable, AddFunctionGraph, AddEventNode, AddCustomEvent, ConnectPins, CompileBlueprint, variable replication/tooltips, enums, structs |
| **level** | 33 | CreateNewLevel, OpenLevel, SaveCurrentLevel, SetWorldGravity, SetActorScale/Tag/Mobility, AddComponent, DuplicateActor, DeleteActor, streaming levels, actor folders |
| **sequencer** | 24 | CreateLevelSequence, AddBindingTrack, AddKeyframe, SetPlaybackRange, camera cuts, audio/fade/event tracks, key interpolation/tangents |
| **material** | 19 | CreateMaterial, AddScalar/Vector/TextureParameter, ConnectExpression, SetBlendMode/ShadingModel, CompileMaterial, CreateMaterialInstance, instance param overrides |
| **umg** | 18 | CreateWidgetBlueprint, AddWidget (TextBlock/Button/Image/ProgressBar), SetTextBlockText/Font, widget position/size/visibility |
| **niagara** | 14 | CreateNiagaraSystem, AddEmitter, emitter enable/SimTarget, system warmup/bounds |
| **physics** | 12 | CreatePhysicsAsset, AddPhysicsBody, SetBodyShape/Mass/CollisionProfile, CreateConstraint, WeldBodies, CreatePhysicalMaterial |
| **ai** | 11 | CreateBehaviorTree, CreateBlackboard, AddBlackboardKey (10 types), BT tasks/decorators/services, EQS |
| **health** | 10 | GetVersion, IsPluginLoaded, ListFunctionsOnObject, DescribeObject, DumpAllCallableFunctions |
| **asset** | 10 | CreateFolder, FindAssets, DeleteAsset, RenameAsset, DuplicateAsset, ImportAsset, ExportAsset, SaveAsset |
| **landscape** | 8 | CreateLandscape, ImportHeightmap/Weightmap, SetLayerInfo, GetHeightAtLocation, landscape splines, grass types |
| **controlrig** | 8 | CreateControlRig, AddControl/Bone, SetControlValue, CompileControlRig |
| **pcg** | 7 | CreatePCGGraph, CreatePCGVolume, ExecutePCGComponent, CleanupPCGComponent |
| **audio** | 7 | CreateMetaSoundSource, CreateSoundCue, attenuation, SoundClass, SoundMix, concurrency, reverb |
| **staticmesh** | 6 | SetNaniteEnabled, SetCollisionComplexity, GenerateSimpleCollision, SetLODScreenSize, SetStaticMeshMaterial |
| **skeletalmesh** | 6 | AddSocket, SetSocketTransform, AddVirtualBone, ListSockets |
| **foliage** | 6 | CreateFoliageType, PaintFoliageAtLocation, RemoveFoliageInRadius |
| **chaos** | 6 | CreateGeometryCollection, SetDamageThreshold, CreateFieldSystem |
| **water** | 5 | CreateWaterBodyLake/River/Ocean, SetWaterMaterial |
| **render** | 5 | CreateMovieRenderConfig, SetRenderResolution/OutputFormat/AntiAliasing |
| **data** | 5 | CreateDataTable, AddDataTableRow, RemoveDataTableRow, ImportDataTableCSV, ListDataTableRows |
| **chooser** | 5 | CreateChooserTable, AddChooserTableColumn/Row, SetChooserTableResult, ListChooserTableRows |
| **sourcecontrol** | 4 | CheckOutFiles, RevertFiles, GetFileStatus, MarkForAdd |

## Plugin Location

The C++ plugin source lives at:
- Source repo: `plugin/UCLIBridge/`
- Installed in projects: `<ProjectDir>/Plugins/UCLIBridge/`

## Adding new C++ functions

1. Write a UFUNCTION in the appropriate C++ library file under `plugin/UCLIBridge/Source/UCLIBridge/`
2. Use `UCLI_OK(value)` / `UCLI_FAIL("error").Hint("hint")` for returns (see `UCLIResponse.h`)
3. Compile the Unreal project
4. Launch Unreal, call `GenerateRegistry()` to auto-update `generated-registry.json`
5. Done — the MCP server picks up new commands automatically

## Key files

- `mcp-server/src/index.ts` — 9 MCP tools, HTTP transport, registry loader (~915 lines)
- `mcp-server/src/recipe-engine.ts` — multi-step workflow executor with interpolation
- `mcp-server/src/recipes/*.json` — pre-built workflow definitions (6 recipes)
- `generated-registry.json` — AUTO-GENERATED from C++, do not edit manually
- `available_functions.json` — 11,540 engine UFUNCTIONs callable directly
- `plugin/UCLIBridge/` — C++ plugin source (the real work)
- `plugin/UCLIBridge/Source/UCLIBridge/Public/UCLIResponse.h` — structured error response system
- `.internal/planning/manifest.md` — what's built and what's remaining
- `.internal/planning/program.md` — agent loop for adding new C++ functions

## Common patterns

### Build
```bash
cd mcp-server && npm run build
```

### Run tests
```bash
cd mcp-server && npm test
```

### Start MCP server (dev mode)
```bash
cd mcp-server && npm run dev
```

### Regenerate registry after C++ changes
```bash
curl -s -X PUT http://localhost:30010/remote/object/call \
  -H "Content-Type: application/json" \
  -d '{"objectPath":"/Script/UCLIBridge.Default__UCLIRegistryGenerator","functionName":"GenerateRegistry","parameters":{}}'
```

## Important notes

- **OpenLevel**: Clears dirty flags + forces GC before LoadMap to avoid the "Old world not cleaned up" assert
- **CloseEditor**: Does NOT save — equivalent to "Don't Save" in the editor dialog
- **Remote Control port**: 30010 (Unreal's default)
- **UE 5.7 specifics**: `ANY_PACKAGE` removed (use `nullptr`), `BlendParameters` protected on BlendSpace, `SavePackage` returns `bool` not `FSavePackageResultStruct` in some overloads
