# Troubleshooting Guide

Common issues and solutions when working with UnrealCLI.

## Connection Failed

**Symptom:** MCP server returns connection errors or timeouts when calling any tool.

**Causes and fixes:**

1. **Unreal Engine is not running.** The MCP server communicates with UE via HTTP on port 30010. Start the editor first.

2. **Remote Control plugin not enabled.** Go to Edit > Plugins, search for "Remote Control API", enable it, and restart the editor.

3. **Wrong port.** The default Remote Control port is 30010. If you changed it in Project Settings > Plugins > Remote Control, update the MCP server configuration to match.

4. **Firewall blocking localhost.** Some security software blocks localhost HTTP traffic. Ensure port 30010 is allowed for local connections.

5. **UCLIBridge plugin not installed.** Bridge commands (unreal_call) require the UCLIBridge plugin in your project's Plugins/ directory. Direct engine calls (unreal_engine_call) and property access work without it.

**Quick test:**

```bash
curl -s http://localhost:30010/remote/info
```

If this returns JSON, the Remote Control API is active. If it times out, UE is not running or the plugin is not enabled.

## Empty Asset Path Returned

**Symptom:** A creation command succeeds (no error) but returns an empty string for the asset path.

**Causes and fixes:**

1. **Package path does not exist.** The target directory must exist in the Content Browser. Use `unreal_call` with `domain=asset, action=create_folder` to create it first.

2. **Invalid asset type for the operation.** For example, trying to create a BlendSpace with a skeleton path that does not exist. The C++ function returns an empty string instead of raising an error.

3. **Asset name conflicts.** If an asset with the same name already exists at that path, some operations silently return empty. Use a unique name or delete the existing asset first.

4. **Trailing slash in package path.** Fixed in v0.1.0, but if you are on an older version, remove trailing slashes from paths like `/Game/Maps/` (use `/Game/Maps` instead).

**Debugging:** The MCP server now checks for empty asset path returns and converts them to explicit errors with hints. If you see "Returned empty asset path -- creation failed", check the input parameters.

## Silent Property Write Failures

**Symptom:** `unreal_write_property` returns success, but the property value did not change.

**Why this happens:** Unreal Engine's Remote Control API silently ignores property writes on certain property types, particularly asset reference properties like `SkeletalMeshAsset`, `StaticMesh`, and `AnimClass`. The HTTP response is 200 OK, but the value is not applied.

**Solution:** The MCP server includes an auto-redirect pattern for known problematic properties. When you write to `SkeletalMeshAsset`, it automatically calls `SetSkeletalMeshAsset()` instead of doing a raw property write. Similarly for `StaticMesh` and other asset reference properties.

For properties not covered by auto-redirect, use `unreal_engine_call` to call the appropriate setter function directly:

```
unreal_engine_call:
  objectPath: "/Script/Engine.Default__SkeletalMeshComponent"
  functionName: "SetSkeletalMeshAsset"
  parameters: { "NewMesh": "/Game/Characters/SK_Mannequin" }
```

**Verification:** The MCP server reads back property values after writes to detect silent failures. If a write is silently ignored, you will see an error with a hint suggesting to use a function call instead.

## CDO Path Format: Colon vs Dot

**Symptom:** Property reads/writes fail with "object not found" when targeting Blueprint component templates.

**The rule:**

- **Blueprint CDO (Class Default Object):** Use a COLON before the component name.
  ```
  /Game/Characters/BP_Player.Default__BP_Player_C:SpringArm
  ```

- **Live actor in a level:** Use a DOT before the component name.
  ```
  /Game/MyLevel.MyLevel:PersistentLevel.BP_Player_1.SpringArm
  ```

**When to use each:**

| Scenario | Format | Example |
|----------|--------|---------|
| Setting defaults on a Blueprint (via AddComponent) | Colon | `...Default__BP_C:ComponentName` |
| Configuring a placed actor in a level | Dot | `...PersistentLevel.ActorName.ComponentName` |

**Debugging:** Use `unreal_discover` with `describeProperties: true` on the object path to verify it resolves correctly. Alternatively, use the health domain's `DescribeObject` to inspect what properties and components are available.

## Unknown Parameter Errors

**Symptom:** Bridge command fails with "unknown parameter" or the parameter is silently ignored.

**Cause:** Parameter names are case-sensitive and must match the registry exactly. For example, `packagepath` will not match `packagePath`.

**Solution:**

1. Use `unreal_discover` with the domain name to see all available commands and their exact parameter names.
2. Check `generated-registry.json` for the precise parameter definitions.
3. Common mistakes:
   - `BlueprintPath` vs `blueprintPath` (registry uses camelCase)
   - `AssetPath` vs `assetPath`
   - `Name` vs `name`

## Trailing Slash Crashes

**Symptom:** Asset creation commands crash or assert with paths ending in `/`.

**Status:** Fixed in v0.1.0. The MCP server now strips trailing slashes from all PackagePath parameters before sending them to Unreal.

**Pattern:** Before the fix, `/Game/Maps/` would cause `FPackageName::IsValidLongPackageName` to assert. The fix normalizes all paths to remove trailing separators.

## Registry Regeneration

**When to regenerate:** After adding, removing, or modifying any C++ UFUNCTION in the UCLIBridge plugin.

**How to regenerate:**

1. Compile the Unreal project with your C++ changes.
2. Launch the editor.
3. Run:

```bash
curl -s -X PUT http://localhost:30010/remote/object/call \
  -H "Content-Type: application/json" \
  -d '{"objectPath":"/Script/UCLIBridge.Default__UCLIRegistryGenerator","functionName":"GenerateRegistry","parameters":{}}'
```

This writes an updated `generated-registry.json` to the project directory. Copy it to the repo root so the MCP server picks it up.

**Note:** The MCP server loads the registry at startup. Restart the server after updating the registry file.

## Module Linking Issues

**Affected domains:** ControlRig, PCG, Chaos

**Symptom:** Compilation errors referencing `ControlRigDeveloper`, `PCGEditor`, or Chaos modules when building the UCLIBridge plugin.

**Cause:** These UE modules have restrictive linking policies or are not available in all build configurations. The corresponding bridge functions are stubbed (return "not yet implemented").

**Workarounds:**

- **ControlRig:** Use `unreal_engine_call` to call ControlRig functions directly, or `unreal_write_property` to set control values.
- **PCG:** Create PCG graphs via `unreal_call` (that works), then use `unreal_write_property` to configure the graph and `unreal_engine_call` to execute it.
- **Chaos:** Asset creation works. For runtime configuration (damage thresholds, clustering), use `unreal_write_property` on the created asset.

See `CAPABILITY_STATUS.md` for the full list of stubbed functions and their reasons.

## Debug Logging

**Enable wire traffic logging:**

Set the environment variable `UE_DEBUG=1` before starting the MCP server:

```bash
UE_DEBUG=1 npx ts-node src/index.ts
```

Or in your MCP configuration:

```json
{
  "env": {
    "UE_DEBUG": "1"
  }
}
```

This logs all HTTP requests and responses between the MCP server and Unreal Engine, including full request bodies and response payloads. Useful for diagnosing parameter mapping issues, unexpected responses, or silent failures.
