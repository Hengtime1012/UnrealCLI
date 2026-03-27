# Recipe Writing Guide

Recipes are multi-step workflows defined as JSON files. They chain together bridge commands, engine calls, and property operations into reusable build sequences. Drop a JSON file into `mcp-server/src/recipes/` and it becomes available through the `unreal_recipe` tool.

## Recipe JSON Schema

A recipe file has this top-level structure:

```json
{
  "name": "my_recipe",
  "description": "What this recipe builds",
  "inputs": [ ... ],
  "steps": [ ... ],
  "outputs": { ... }
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| name | string | Yes | Unique identifier (snake_case). Used as the recipe name in `unreal_recipe`. |
| description | string | Yes | Human-readable summary of what the recipe creates. |
| inputs | RecipeParam[] | Yes | Parameters the caller must (or can) provide. |
| steps | RecipeStep[] | Yes | Ordered list of operations to execute. |
| outputs | Record<string, string> | No | Key-value map of results to return. Values use interpolation syntax. |

## Input Definitions

Each input declares a parameter the recipe accepts:

```json
{
  "name": "packagePath",
  "type": "string",
  "description": "Content Browser path for the new asset",
  "required": true,
  "default": "/Game/MyAssets"
}
```

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| name | string | Yes | Parameter name, referenced as `$input.name` in steps. |
| type | `"string"` `"int"` `"float"` `"bool"` | Yes | Expected value type. |
| description | string | Yes | Explains what this parameter controls. |
| required | boolean | No | Defaults to true. Set false for optional inputs. |
| default | string/number/boolean | No | Value used when the caller omits this input. |

If an input is required and has no default, the recipe engine returns an error before executing any steps.

## Step Types

Each step has a `type` field that determines how it executes:

### bridge -- Call a UCLIBridge command

```json
{
  "label": "Create the blueprint",
  "type": "bridge",
  "domain": "blueprint",
  "action": "create_blueprint",
  "params": {
    "packagePath": "$input.packagePath",
    "name": "$input.bpName",
    "parentClass": "Character"
  },
  "as": "bp"
}
```

The `domain` and `action` must match an entry in `generated-registry.json`. Parameter names must match the registry's local names (not the C++ remote names -- the engine handles mapping).

### engine -- Call an engine UFUNCTION directly

```json
{
  "label": "Spawn actor in level",
  "type": "engine",
  "objectPath": "/Script/UnrealEd.Default__EditorActorSubsystem",
  "functionName": "SpawnActorFromClass",
  "params": {
    "ActorClass": "/Script/Engine.CameraActor",
    "Location": { "X": 0, "Y": 0, "Z": 200 }
  },
  "as": "camera"
}
```

Use this for the 11,540+ engine functions that do not have bridge wrappers.

### property_write -- Set a property on a UObject

```json
{
  "label": "Set arm length",
  "type": "property_write",
  "objectPath": "$bp.assetPath.Default__$input.bpName_C:SpringArm",
  "propertyName": "TargetArmLength",
  "params": { "value": 300 }
}
```

### property_read -- Read a property from a UObject

```json
{
  "label": "Read current arm length",
  "type": "property_read",
  "objectPath": "$bp.assetPath.Default__$input.bpName_C:SpringArm",
  "propertyName": "TargetArmLength",
  "params": {},
  "as": "armLength"
}
```

## Step Fields Reference

| Field | Type | Required | Description |
|-------|------|----------|-------------|
| label | string | Yes | Human-readable description shown in progress output. |
| type | string | Yes | One of: `bridge`, `engine`, `property_write`, `property_read`. |
| domain | string | bridge only | Bridge domain (e.g., "blueprint", "material"). |
| action | string | bridge only | Bridge action (e.g., "create_blueprint"). |
| objectPath | string | engine/property | UObject path to call or read/write on. |
| functionName | string | engine only | UFUNCTION name to invoke. |
| propertyName | string | property only | Property to read or write. |
| params | object | Yes | Parameters passed to the operation. Values support interpolation. |
| as | string | No | Alias for this step's results. Default is `step0`, `step1`, etc. |
| optional | boolean | No | If true, failure does not stop the recipe. Default false. |
| verify | boolean | No | If true (or if step returns an assetPath), verify asset exists after creation. Default true for asset-creating steps. |

## Interpolation Syntax

Recipes use `$source.field` syntax to reference inputs and previous step results.

### Input references: `$input.paramName`

References a value from the recipe's inputs:

```json
"params": { "name": "$input.sequenceName" }
```

### Step references: `$alias.field` or `$stepN.field`

References a return value from a previous step:

```json
"params": { "sequencePath": "$seq.assetPath" }
```

If you used `"as": "seq"` on the step, reference it as `$seq`. Without an alias, use the default `$step0`, `$step1`, etc.

### Available step result fields

After a step executes, these fields are available:

| Field | Description |
|-------|-------------|
| returnValue | The raw ReturnValue from the UE response. |
| assetPath | Asset path (only for bridge commands that return assetPath). |
| id | String return value (GUID or path). |
| raw | The complete raw response object. |

### Type preservation

If an interpolation reference is the entire string value (`"$input.frameRate"`), the original type is preserved (number stays a number). If it is embedded in a larger string (`"/Game/$input.folder/Assets"`), it is converted to a string via `String()`.

## Optional Steps

Mark a step as `"optional": true` to allow the recipe to continue even if that step fails:

```json
{
  "label": "Add fade track",
  "type": "bridge",
  "domain": "sequencer",
  "action": "add_fade_track",
  "params": { "sequencePath": "$seq.assetPath" },
  "optional": true
}
```

Use this for non-critical enhancements (fade tracks, cosmetic settings) that should not block the rest of the recipe.

## Auto-Verification

For bridge steps that return an asset path, the recipe engine automatically verifies the asset exists by calling `DoesAssetExist`. If the asset was not actually created (silent failure), the step is marked as failed.

You can disable this with `"verify": false` if the step does not create a persistent asset:

```json
{
  "label": "Compile blueprint",
  "type": "bridge",
  "domain": "blueprint",
  "action": "compile_blueprint",
  "params": { "blueprintPath": "$bp.assetPath" },
  "verify": false
}
```

## Worked Example: Simple Material Recipe

Here is a complete recipe that creates a material with a base color parameter:

```json
{
  "name": "simple_material",
  "description": "Creates a material with a single vector parameter for base color.",
  "inputs": [
    {
      "name": "packagePath",
      "type": "string",
      "description": "Content Browser folder",
      "default": "/Game/Materials"
    },
    {
      "name": "materialName",
      "type": "string",
      "description": "Name for the new material",
      "default": "M_Simple"
    },
    {
      "name": "defaultColor",
      "type": "string",
      "description": "Default color as R,G,B,A (0-1 range)",
      "default": "0.8,0.2,0.2,1.0"
    }
  ],
  "steps": [
    {
      "label": "Create material asset",
      "type": "bridge",
      "domain": "material",
      "action": "create_material",
      "params": {
        "packagePath": "$input.packagePath",
        "name": "$input.materialName"
      },
      "as": "mat"
    },
    {
      "label": "Add base color vector parameter",
      "type": "bridge",
      "domain": "material",
      "action": "add_vector_parameter",
      "params": {
        "materialPath": "$mat.assetPath",
        "parameterName": "BaseColor",
        "defaultValue": "$input.defaultColor"
      },
      "as": "colorParam"
    },
    {
      "label": "Connect color to base color pin",
      "type": "bridge",
      "domain": "material",
      "action": "connect_expression",
      "params": {
        "materialPath": "$mat.assetPath",
        "fromExpression": "$colorParam.id",
        "toProperty": "BaseColor"
      }
    },
    {
      "label": "Compile material",
      "type": "bridge",
      "domain": "material",
      "action": "compile_material",
      "params": {
        "materialPath": "$mat.assetPath"
      },
      "verify": false
    }
  ],
  "outputs": {
    "materialPath": "$mat.assetPath",
    "colorParameterName": "BaseColor"
  }
}
```

**To use this recipe:**

1. Save as `mcp-server/src/recipes/simple-material.json`.
2. Rebuild the MCP server: `cd mcp-server && npm run build`.
3. Restart the MCP server.
4. Call via the `unreal_recipe` tool:
   ```
   unreal_recipe(recipeName="simple_material", inputs={"materialName": "M_MyMaterial"})
   ```

## Testing Recipes Against Live UE

1. Start Unreal Engine with the UCLIBridge plugin installed.
2. Start the MCP server: `cd mcp-server && npm run dev`.
3. Call the recipe through your LLM client or directly via the MCP protocol.
4. Check the step results in the response -- each step shows success/failure, returned data, and verification status.
5. Open the Content Browser in UE to confirm assets were created.

**Tips for debugging:**

- Set `UE_DEBUG=1` to see wire traffic between the server and UE.
- Use `unreal_discover` to verify command names and parameter spellings before writing recipe steps.
- Start with a minimal recipe (1-2 steps) and add complexity incrementally.
- Use `"optional": true` on steps you are unsure about during development.
- If a step fails, the recipe stops and returns partial results with the error message. The `completedSteps` field tells you exactly where it stopped.
