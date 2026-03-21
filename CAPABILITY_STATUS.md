# Capability Status

What works today, what's stubbed, and what needs the plugin.

Last verified: 2026-03-20 against UE 5.7 + GameAnimationSample project.

## Quick Summary

| Status | Count | Description |
|--------|-------|-------------|
| Live | 258 | Tested or fully implemented in C++ |
| Stub | 27 | Function exists but returns "not yet implemented" |
| Total Bridge | 285 | Custom UFUNCTIONs in the UCLIBridge plugin |
| Engine Direct | 11,540+ | Callable via Remote Control without any bridge code |

## Fully Implemented (231 functions)

All bridge commands require the UCLIBridge plugin.

| Domain | Funcs | Capabilities |
|--------|-------|-------------|
| animation | 46 | Montages, blend spaces, AnimBPs, PoseSearch, curves |
| blueprint | 35 | Create, variables, functions, events, nodes, compile |
| level | 28 | Levels, actors, components, streaming, world settings |
| sequencer | 22 | Sequences, tracks, keyframes, camera cuts, interpolation |
| material | 19 | Materials, expressions, parameters, instances, compile |
| umg | 15 | Widget BPs, text/button/image/progress, layout |
| physics | 12 | Physics assets, bodies, shapes, constraints, materials |
| niagara | 11 | Systems, emitters, properties, sim targets, warmup |
| asset | 10 | Find, delete, rename, duplicate, import, export, save |
| landscape | 8 | Create, heightmap, weightmap, layers, splines, grass |
| audio | 7 | MetaSound, SoundCue, attenuation, class, mix, reverb |
| health | 6 | Version, plugin check, function listing, describe, audit |
| skeletalmesh | 6 | Sockets, transforms, virtual bones, preview mesh |
| staticmesh | 6 | Nanite, collision, LODs, materials |
| chooser | 5 | Chooser tables, columns, rows, results |
| data | 5 | DataTables, rows, CSV import |
| sourcecontrol | 4 | Checkout, revert, status, mark for add |

## Partially Implemented (27 functions live, 27 stubbed)

| Domain | Live | Stubs | What works | What's stubbed |
|--------|------|-------|-----------|---------------|
| controlrig | 2 | 6 | Create, Compile | AddControl, AddBone, SetControlValue, List (module linking) |
| pcg | 1 | 6 | CreatePCGGraph | Volume, nodes, execute, cleanup (module constraints) |
| foliage | 1 | 5 | CreateFoliageType | Paint, remove, density, list, count |
| chaos | 1 | 5 | CreateGeometryCollection | Damage, cluster, field, material |
| render | 2 | 3 | CreateMovieRenderConfig, List | Resolution, format, AA (use `unreal_write_property`) |
| ai | 6 | 2 | Create, blackboard keys | AddBTDecorator, AddBTService (UE 5.7 API changes) |
| water | 3 | 2 | Lake, River, Ocean creation | SetWaterMaterial, SetWaveSettings (use `unreal_write_property`) |

## What Doesn't Need the Plugin

These capabilities work via direct engine calls (`unreal_engine_call`) or property access (`unreal_read_property` / `unreal_write_property`) — no UCLIBridge plugin required:

| Capability | How | Example |
|---|---|---|
| Read/write any UObject property | `/remote/object/property` | Set TargetArmLength, assign meshes, configure physics |
| Call 11,540+ engine UFUNCTIONs | `/remote/object/call` | KismetMathLibrary, GameplayStatics, EditorAssetLibrary |
| Get selected actors | EditorActorSubsystem | `GetSelectedLevelActors`, `GetAllLevelActors` |
| Get selected assets | EditorUtilityLibrary | `GetSelectedAssetData` |
| Check asset existence | EditorAssetLibrary | `DoesAssetExist` |
| Material parameter queries | MaterialEditingLibrary | `GetScalarParameterNames`, `GetTextureParameterNames` |
| Spawn actors | EditorActorSubsystem | `SpawnActorFromClass`, `SpawnActorFromObject` |
| Set actor transforms | Direct property write | `RelativeLocation`, `RelativeRotation`, `RelativeScale3D` |
| Configure components | Direct property write | Any property on any component |

## Stub Details

### Why functions are stubbed

| Reason | Domains Affected | Workaround |
|--------|-----------------|------------|
| Module linking crashes | ControlRig, PCG | Use `unreal_engine_call` or `unreal_write_property` for configuration |
| UE 5.7 API changes | AI (2 functions) | BT decorators/services API changed; use engine calls |
| Deferred to property access | Water, Render | Use `unreal_write_property` to set config properties directly |
| Implementation pending | Chaos, Foliage | Asset creation works; runtime operations need more development |

### All 27 stubbed functions

| Domain | Function | Reason |
|--------|----------|--------|
| ai | AddBTDecorator | UE 5.7 API changes |
| ai | AddBTService | UE 5.7 API changes |
| chaos | SetDamageThreshold | Not yet implemented |
| chaos | SetClusterSettings | Not yet implemented |
| chaos | CreateFieldSystem | Not yet implemented |
| chaos | ListGeometryCollectionLevels | Not yet implemented |
| chaos | SetGeometryCollectionMaterial | Not yet implemented |
| controlrig | AddControl | ControlRigDeveloper module linking |
| controlrig | AddBone | ControlRigDeveloper module linking |
| controlrig | SetControlValue | ControlRigDeveloper module linking |
| controlrig | ListControls | ControlRigDeveloper module linking |
| controlrig | ListBones | ControlRigDeveloper module linking |
| controlrig | SetControlParent | ControlRigDeveloper module linking |
| foliage | PaintFoliageAtLocation | Not yet implemented |
| foliage | RemoveFoliageInRadius | Not yet implemented |
| foliage | SetFoliageDensity | Not yet implemented |
| foliage | ListFoliageTypes | Not yet implemented |
| foliage | GetFoliageCountInRadius | Not yet implemented |
| pcg | CreatePCGVolume | PCG module constraints |
| pcg | ListPCGNodes | PCG module constraints |
| pcg | ExecutePCGComponent | PCG module constraints |
| pcg | SetPCGGraphOnVolume | PCG module constraints |
| pcg | CleanupPCGComponent | PCG module constraints |
| pcg | SetPCGVolumeSize | PCG module constraints |
| render | SetRenderResolution | Use unreal_write_property |
| render | SetRenderOutputFormat | Use unreal_write_property |
| render | SetRenderAntiAliasing | Use unreal_write_property |
| water | SetWaterMaterial | Use unreal_write_property |
| water | SetWaveSettings | Use unreal_write_property |

## Recipes Status

All 6 recipes are fully defined in JSON. They depend only on live bridge commands.

| Recipe | Steps | All Commands Live | Tested |
|--------|-------|-------------------|--------|
| weather_system | 34 | Yes | No — needs live test |
| third_person_character | 17 | Yes | No — needs live test |
| pbr_master_material | 15 | Yes | No — needs live test |
| ai_enemy | 11 | Yes | No — needs live test |
| cinematic_sequence | 5 | Yes | No — needs live test |
| game_hud | 10 | Yes | No — needs live test |

## Python Transport

**Not used.** No functions depend on the Python bridge. The archived `ucli/` workspace had Python transport code for `paint_landscape` and `create_spline`, but these were never wired into the current MCP server.

## Experimental / Planned

| Feature | Status |
|---------|--------|
| Transactions (`GEditor->BeginTransaction`) | Planned — translator exists but not wired to C++ |
| Transport retry/backoff | Planned — MCP server has timeouts but no retry |
| Auto-generated parameter descriptions from C++ | Planned — registry has types but not descriptions |
| Recipe-writing by LLM | Possible — recipes are just JSON files |
