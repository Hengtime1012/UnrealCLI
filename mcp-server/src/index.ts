#!/usr/bin/env node

/**
 * UnrealCLI MCP Server
 *
 * Exposes UnrealCLI bridge commands as MCP tools for LLM agents.
 * Design goal: an LLM should be able to build complex Unreal systems
 * (weather, AI, cinematics) by chaining these tools — and get clear
 * feedback when something fails so it can self-correct.
 *
 * Tools are kept to ~7 to avoid blowing up the context window.
 * The LLM discovers available commands via `unreal_discover`.
 */

import { McpServer } from "@modelcontextprotocol/sdk/server/mcp.js";
import { StdioServerTransport } from "@modelcontextprotocol/sdk/server/stdio.js";
import { z } from "zod";
import { readFileSync, existsSync, readdirSync } from "fs";
import { resolve, dirname } from "path";
import { fileURLToPath } from "url";
import { executeRecipe, type Recipe } from "./recipe-engine.js";
import { type CommandSpec, isStructuredEnvelope, safeJsonParse, coerceParam } from "./utils.js";
import { findUEProcess, getLatestCrashInfo, killUEProcess, waitForExit, launchUE } from "./process.js";

// ── Load registry ─────────────────────────────────────────────────────

const __dirname = dirname(fileURLToPath(import.meta.url));

function loadRegistry(): Record<string, CommandSpec> {
  // Try multiple paths — works in dev and built contexts
  const candidates = [
    resolve(__dirname, "../../generated-registry.json"),   // from mcp-server/dist/
    resolve(__dirname, "../generated-registry.json"),       // from mcp-server/src/ (tsx dev)
    resolve(process.cwd(), "generated-registry.json"),      // from project root cwd
  ];

  for (const p of candidates) {
    if (existsSync(p)) {
      const content = readFileSync(p, "utf-8");
      const parsed = safeJsonParse(content);
      if (parsed && typeof parsed === "object") return parsed as Record<string, CommandSpec>;
      console.error(`WARNING: generated-registry.json at ${p} contains invalid JSON`);
    }
  }

  console.error("WARNING: generated-registry.json not found, bridge commands unavailable");
  return {};
}

const registry = loadRegistry();

// ── Load recipes ──────────────────────────────────────────────────────

function loadRecipes(): Map<string, Recipe> {
  const recipes = new Map<string, Recipe>();
  const recipeDirs = [
    resolve(__dirname, "recipes"),
    resolve(__dirname, "../src/recipes"),
    resolve(process.cwd(), "mcp-server/src/recipes"),
  ];

  for (const dir of recipeDirs) {
    if (!existsSync(dir)) continue;
    try {
      const files = readdirSync(dir).filter(f => f.endsWith(".json"));
      for (const file of files) {
        try {
          const recipe: Recipe = JSON.parse(readFileSync(resolve(dir, file), "utf-8"));
          recipes.set(recipe.name, recipe);
        } catch (e) {
          console.error(`WARNING: Failed to load recipe ${file}:`, e);
        }
      }
    } catch { /* dir not readable */ }
    if (recipes.size > 0) break; // Use first directory that has recipes
  }

  return recipes;
}

const recipes = loadRecipes();

// ── Domain → objectPath mapping ───────────────────────────────────────

const DOMAIN_OBJECT_PATHS: Record<string, string> = {
  health: "/Script/UCLIBridge.Default__UCLIBridgeLibrary",
  blueprint: "/Script/UCLIBridge.Default__UCLIBlueprintLibrary",
  material: "/Script/UCLIBridge.Default__UCLIMaterialLibrary",
  sequencer: "/Script/UCLIBridge.Default__UCLISequencerLibrary",
  animation: "/Script/UCLIBridge.Default__UCLIAnimationLibrary",
  niagara: "/Script/UCLIBridge.Default__UCLINiagaraLibrary",
  umg: "/Script/UCLIBridge.Default__UCLIWidgetLibrary",
  level: "/Script/UCLIBridge.Default__UCLILevelLibrary",
  asset: "/Script/UCLIBridge.Default__UCLIAssetLibrary",
  physics: "/Script/UCLIBridge.Default__UCLIPhysicsLibrary",
  ai: "/Script/UCLIBridge.Default__UCLIAILibrary",
  data: "/Script/UCLIBridge.Default__UCLIDataLibrary",
  landscape: "/Script/UCLIBridge.Default__UCLILandscapeLibrary",
  controlrig: "/Script/UCLIBridge.Default__UCLIControlRigLibrary",
  audio: "/Script/UCLIBridge.Default__UCLIAudioLibrary",
  pcg: "/Script/UCLIBridge.Default__UCLIPCGLibrary",
  skeletalmesh: "/Script/UCLIBridge.Default__UCLISkeletalMeshLibrary",
  staticmesh: "/Script/UCLIBridge.Default__UCLIStaticMeshLibrary",
  render: "/Script/UCLIBridge.Default__UCLIRenderLibrary",
  sourcecontrol: "/Script/UCLIBridge.Default__UCLISourceControlLibrary",
  foliage: "/Script/UCLIBridge.Default__UCLIFoliageLibrary",
  chaos: "/Script/UCLIBridge.Default__UCLIChaosLibrary",
  water: "/Script/UCLIBridge.Default__UCLIWaterLibrary",
  chooser: "/Script/UCLIBridge.Default__UCLIChooserTableLibrary",
};

// ── HTTP transport ────────────────────────────────────────────────────

const UE_HOST = process.env.UE_HOST ?? "localhost";
const UE_PORT = process.env.UE_PORT ?? "30010";
const UE_CALL_TIMEOUT = parseInt(process.env.UE_CALL_TIMEOUT_MS ?? "30000", 10);
const UE_PROP_TIMEOUT = parseInt(process.env.UE_PROPERTY_TIMEOUT_MS ?? "15000", 10);
const UE_DEBUG = process.env.UE_DEBUG === "1";
const BASE_URL = `http://${UE_HOST}:${UE_PORT}/remote`;

let lastSuccessfulCall = 0;
let consecutiveFailures = 0;

function debugLog(msg: string): void {
  if (UE_DEBUG) console.error(`[UCLI] ${msg}`);
}

async function checkConnection(): Promise<boolean> {
  try {
    const res = await fetch(`${BASE_URL}/object/call`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ objectPath: "/Script/UCLIBridge.Default__UCLIBridgeLibrary", functionName: "GetVersion", parameters: {} }),
      signal: AbortSignal.timeout(3000),
    });
    if (res.ok) { lastSuccessfulCall = Date.now(); return true; }
    return false;
  } catch { return false; }
}

async function ueCall(objectPath: string, functionName: string, parameters: Record<string, unknown>): Promise<{ success: boolean; data: unknown; error?: string }> {
  debugLog(`CALL ${objectPath}::${functionName} ${JSON.stringify(parameters).slice(0, 500)}`);

  // Health check if stale (more aggressive after failures)
  const staleDuration = consecutiveFailures > 0 ? 5_000 : 60_000;
  if (Date.now() - lastSuccessfulCall > staleDuration) {
    const alive = await checkConnection();
    if (!alive) {
      const proc = await findUEProcess();
      if (!proc) {
        return {
          success: false,
          data: null,
          error: `Unreal Editor is not running. Use unreal_editor(action="launch") to start it.`,
        };
      }
      return {
        success: false,
        data: null,
        error: `Unreal Engine is not responding on port ${UE_PORT} but process is alive (PID ${proc.pid}). This may indicate a popup dialog is blocking, or the editor is still loading.`,
      };
    }
  }

  try {
    const res = await fetch(`${BASE_URL}/object/call`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify({ objectPath, functionName, parameters }),
      signal: AbortSignal.timeout(UE_CALL_TIMEOUT),
    });

    if (!res.ok) {
      const text = await res.text().catch((e: Error) => `(could not read response: ${e.message})`);
      return { success: false, data: null, error: `HTTP ${res.status} ${res.statusText}: ${text}` };
    }

    const json = await res.json();
    lastSuccessfulCall = Date.now();
    consecutiveFailures = 0;
    debugLog(`RESP OK ${JSON.stringify(json).slice(0, 200)}`);
    return { success: true, data: json };
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    consecutiveFailures++;
    debugLog(`RESP FAIL (${consecutiveFailures} consecutive) ${msg}`);

    // Check if UE process is still alive
    const proc = await findUEProcess();

    if (!proc) {
      consecutiveFailures = 0;
      const crashInfo = await getLatestCrashInfo();
      const crashDetail = crashInfo ? ` Last crash: ${crashInfo}` : "";
      return {
        success: false,
        data: null,
        error: `Unreal Editor has crashed or been closed (process not found).${crashDetail} Use unreal_editor(action="launch") to restart.`,
      };
    }

    if (consecutiveFailures >= 3) {
      return {
        success: false,
        data: null,
        error: `Unreal Editor appears hung — ${consecutiveFailures} consecutive failures but process is alive (PID ${proc.pid}). This may be caused by a modal dialog blocking the editor. Try unreal_editor(action="shutdown", forceKill=true) then restart.`,
      };
    }

    return {
      success: false,
      data: null,
      error: `Connection failed: ${msg}. Is Unreal running with Remote Control on port ${UE_PORT}?`,
    };
  }
}

async function ueProperty(objectPath: string, propertyName: string, access: "READ_ACCESS" | "WRITE_ACCESS", propertyValue?: unknown): Promise<{ success: boolean; data: unknown; error?: string }> {
  try {
    const body: Record<string, unknown> = { objectPath, propertyName, access };
    if (access === "WRITE_ACCESS" && propertyValue !== undefined) {
      body.propertyValue = propertyValue;
    }

    const res = await fetch(`${BASE_URL}/object/property`, {
      method: "PUT",
      headers: { "content-type": "application/json" },
      body: JSON.stringify(body),
      signal: AbortSignal.timeout(UE_PROP_TIMEOUT),
    });

    if (!res.ok) {
      const text = await res.text().catch((e: Error) => `(could not read response: ${e.message})`);
      return { success: false, data: null, error: `HTTP ${res.status} ${res.statusText}: ${text}` };
    }

    const text = await res.text();
    if (!text) return { success: true, data: {} };
    const parsed = safeJsonParse(text);
    if (parsed === undefined) {
      return { success: false, data: null, error: `Malformed JSON response from Unreal: ${text.slice(0, 200)}` };
    }
    return { success: true, data: parsed };
  } catch (err) {
    const msg = err instanceof Error ? err.message : String(err);
    return { success: false, data: null, error: `Property access failed: ${msg}` };
  }
}

// ── Param coercion (matches registry-executor.ts) ─────────────────────

// ── Build domain summaries for discovery ──────────────────────────────

function getDomainSummary(domain: string): string {
  const actions: string[] = [];
  for (const [key, spec] of Object.entries(registry)) {
    if (key.startsWith(domain + ".")) {
      const action = key.slice(domain.length + 1);
      const paramNames = Object.keys(spec.params);
      const paramStr = paramNames.length > 0 ? `(${paramNames.join(", ")})` : "()";
      actions.push(`  ${action}${paramStr} → ${spec.returns}`);
    }
  }
  return actions.join("\n");
}

function getAllDomains(): string[] {
  const domains = new Set<string>();
  for (const key of Object.keys(registry)) {
    domains.add(key.split(".")[0]);
  }
  return [...domains].sort();
}

// ── MCP Server setup ──────────────────────────────────────────────────

const server = new McpServer({
  name: "UnrealCLI",
  version: "0.1.0",
});

// ── TOOL: unreal_call ─────────────────────────────────────────────────
// The main workhorse. Calls any of the 285 bridge commands.

server.tool(
  "unreal_call",
  `Call a UCLIBridge command. This is the primary tool for creating and modifying Unreal Engine assets.

USAGE: Provide domain + action (e.g. domain="blueprint", action="create_blueprint") and params as a JSON object.
Use "unreal_discover" first to see available actions and their required params for a domain.

CRITICAL RULES FOR SUCCESS:
1. ALWAYS check the "success" field in the response. If false, read the error and fix it before continuing.
2. Asset creation commands (create_blueprint, create_material, etc.) return an assetPath — save it and use it in subsequent calls.
3. After creating an asset, use "unreal_verify_asset" to confirm it exists before building on it.
4. Blueprint CDO property paths use COLON not DOT: /Game/BP.Default__BP_C:ComponentName
5. Compile blueprints/materials AFTER making all changes, not after each change.

RETURN VALUE TYPES:
- assetPath: "/Game/Path/AssetName.AssetName" — use this path in subsequent calls
- nodeId: GUID string for blueprint nodes — use for ConnectPins
- trackId: GUID string for sequencer tracks — use for AddKeyframe
- bool: true/false success indicator
- queryResults: array of results
- compilationResult: { success, errors? }`,
  {
    domain: z.string().describe("Domain name (e.g. blueprint, material, level, animation, sequencer, niagara, ai, physics, etc.)"),
    action: z.string().describe("Action name within the domain (e.g. create_blueprint, add_variable, compile_blueprint)"),
    params: z.record(z.string(), z.unknown()).default({}).describe("Parameters as a JSON object. Use unreal_discover to find required params for an action."),
  },
  async ({ domain, action, params }) => {
    const key = `${domain}.${action}`;
    const spec = registry[key];

    if (!spec) {
      const available = getDomainSummary(domain);
      const hint = available
        ? `Available actions in "${domain}":\n${available}`
        : `Unknown domain "${domain}". Available domains: ${getAllDomains().join(", ")}`;

      return {
        content: [{ type: "text", text: JSON.stringify({ success: false, error: `Unknown command "${key}".`, hint }, null, 2) }],
        isError: true,
      };
    }

    const objectPath = DOMAIN_OBJECT_PATHS[domain];
    if (!objectPath) {
      return {
        content: [{ type: "text", text: JSON.stringify({ success: false, error: `No C++ library for domain "${domain}"` }) }],
        isError: true,
      };
    }

    // Map params using the registry spec
    const remoteParams: Record<string, unknown> = {};
    const missingRequired: string[] = [];

    for (const [localName, paramSpec] of Object.entries(spec.params)) {
      const value = params[localName];
      if (value === undefined && paramSpec.default === undefined && paramSpec.type === "string") {
        // String params with no default are likely required
        missingRequired.push(localName);
      }
      remoteParams[paramSpec.remoteName] = coerceParam(value, paramSpec);
    }

    // Detect unrecognized parameter names — these would be silently ignored by UE
    const knownParams = new Set(Object.keys(spec.params));
    const unknownParams = Object.keys(params).filter(k => !knownParams.has(k));
    if (unknownParams.length > 0) {
      const validNames = Object.keys(spec.params).join(", ");
      return {
        content: [{ type: "text", text: JSON.stringify({
          success: false,
          error: `Unknown parameter(s): ${unknownParams.join(", ")}. These would be silently ignored by Unreal.`,
          hint: `Valid parameters for ${key}: ${validNames}`,
        }, null, 2) }],
        isError: true,
      };
    }

    // Warn about potentially missing params (but still try — Unreal may have defaults)
    let warning: string | undefined;
    if (missingRequired.length > 0 && Object.keys(params).length === 0) {
      warning = `Possibly missing params: ${missingRequired.join(", ")}. Check unreal_discover for required params.`;
    }

    const result = await ueCall(objectPath, spec.functionName, remoteParams);

    // Enhance the response with typed return value
    const response: Record<string, unknown> = {
      success: result.success,
      command: key,
    };

    if (result.success) {
      const raw = result.data as Record<string, unknown>;
      let rv = raw?.ReturnValue;

      // Detect structured error responses from UCLIResponse.h pattern
      // These look like: {"ok":false,"error":"Could not load skeleton","hint":"Use FindAssets..."}
      if (typeof rv === "string" && rv.startsWith('{"ok":')) {
        const parsed = safeJsonParse(rv);
        if (isStructuredEnvelope(parsed)) {
          if (!parsed.ok) {
            response.success = false;
            response.error = parsed.error ?? "Operation failed (structured error from C++)";
            if (parsed.hint) response.hint = parsed.hint;
            response.rawResponse = raw;
          } else {
            // Unwrap the envelope — use the inner value as the return value
            rv = parsed.value;
            raw.ReturnValue = rv;
          }
        }
      }

      // Detect silent failures: empty string when expecting an asset path
      if (response.success !== false && spec.returns === "assetPath" && (rv === "" || rv === null || rv === undefined)) {
        response.success = false;
        response.error = `Command returned empty asset path — the operation likely failed inside Unreal. Check that input paths exist and are valid.`;
        response.rawResponse = raw;
      } else if (response.success !== false && spec.returns === "bool" && rv === false) {
        response.success = false;
        response.error = `Command returned false — the operation failed. Check parameter values.`;
        response.rawResponse = raw;
      } else if (response.success !== false) {
        // Map return values to friendly fields
        switch (spec.returns) {
          case "assetPath":
            response.assetPath = String(rv);
            response.note = "Use this assetPath in subsequent commands that reference this asset.";
            break;
          case "nodeId":
            response.nodeId = String(rv);
            response.note = "Use this nodeId for ConnectPins or other node operations.";
            break;
          case "trackId":
            response.trackId = String(rv);
            response.note = "Use this trackId for AddKeyframe or track operations.";
            break;
          case "stateId":
            response.stateId = String(rv);
            break;
          case "expressionId":
            response.expressionId = String(rv);
            response.note = "Use this expression name for ConnectExpression.";
            break;
          case "queryResults":
            response.results = rv;
            break;
          case "compilationResult":
            response.compilationResult = rv;
            break;
          case "message":
            response.message = String(rv);
            break;
          case "bool":
            response.result = rv;
            break;
          default:
            response.rawResponse = raw;
        }
      }
    } else {
      response.error = result.error;
    }

    if (warning) response.warning = warning;

    return {
      content: [{ type: "text", text: JSON.stringify(response, null, 2) }],
      isError: !result.success,
    };
  }
);

// ── TOOL: unreal_engine_call ──────────────────────────────────────────
// Calls any of the 11,540+ engine UFUNCTIONs directly (no bridge needed).

server.tool(
  "unreal_engine_call",
  `Call any Unreal Engine UFUNCTION directly via Remote Control (no bridge plugin needed).
This gives access to 11,540+ engine functions like KismetMathLibrary, GameplayStatics, EditorAssetLibrary, etc.

Common object paths:
- /Script/Engine.Default__KismetMathLibrary (741 math functions)
- /Script/Engine.Default__GameplayStatics (141 gameplay functions)  
- /Script/Engine.Default__KismetSystemLibrary (292 system functions)
- /Script/EditorScriptingUtilities.Default__EditorAssetLibrary (39 asset functions)
- /Script/MaterialEditor.Default__MaterialEditingLibrary (57 material functions)
- /Script/UnrealEd.Default__EditorActorSubsystem (actor management)
- /Script/Blutility.Default__EditorUtilityLibrary (editor utilities)

Use unreal_call with domain="health" action="list_functions_on_object" to discover functions on any class.`,
  {
    objectPath: z.string().describe("UObject path, e.g. /Script/Engine.Default__GameplayStatics"),
    functionName: z.string().describe("Function name, e.g. SpawnActor, GetAllLevelActors"),
    parameters: z.record(z.string(), z.unknown()).default({}).describe("Function parameters as JSON"),
  },
  async ({ objectPath, functionName, parameters }) => {
    const result = await ueCall(objectPath, functionName, parameters);
    return {
      content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      isError: !result.success,
    };
  }
);

// ── TOOL: unreal_read_property ────────────────────────────────────────

server.tool(
  "unreal_read_property",
  `Read any property on any UObject in Unreal Engine.

IMPORTANT: Location/Rotation are on COMPONENTS, not actors. Use <ActorPath>.<ComponentName>.
For Blueprint CDO properties, use COLON: /Game/BP.Default__BP_C:ComponentName

Common properties:
- SpringArmComponent: TargetArmLength, bEnableCameraLag, CameraLagSpeed
- SkeletalMeshComponent: SkeletalMeshAsset, AnimClass
- StaticMeshComponent: StaticMesh
- SceneComponent: RelativeLocation, RelativeRotation, RelativeScale3D
- Actor: Tags, bHidden, bCanBeDamaged`,
  {
    objectPath: z.string().describe("Full object path including component, e.g. /Game/Level:PersistentLevel.Actor_1.DefaultSceneRoot"),
    propertyName: z.string().describe("Property name, e.g. RelativeLocation, TargetArmLength"),
  },
  async ({ objectPath, propertyName }) => {
    const result = await ueProperty(objectPath, propertyName, "READ_ACCESS");
    return {
      content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      isError: !result.success,
    };
  }
);

// ── TOOL: unreal_write_property ───────────────────────────────────────

server.tool(
  "unreal_write_property",
  `Write any property on any UObject in Unreal Engine.

IMPORTANT PATTERNS:
- For placed actor components: /Game/Level.Level:PersistentLevel.Actor_1.ComponentName
- For Blueprint CDO defaults: /Game/Path/BP.Default__BP_C:ComponentName (COLON not DOT)
- Attaching components: set AttachParent to the parent component's CDO path

Examples:
- Set arm length: objectPath="..:SpringArm", propertyName="TargetArmLength", value=300
- Enable camera lag: propertyName="bEnableCameraLag", value=true
- Assign mesh: propertyName="SkeletalMeshAsset", value="/Game/Characters/SK_Mesh" (auto-redirects to SetSkeletalMeshAsset)
- Assign anim BP: propertyName="AnimClass", value="/Game/Anim/ABP_Char.ABP_Char_C"

NOTE: Asset reference properties (SkeletalMeshAsset, StaticMesh) are automatically set via
function calls instead of property writes, because UE silently ignores property writes for these.
All writes are verified with a read-back — if a write silently fails, you'll get an error with a hint.`,
  {
    objectPath: z.string().describe("Full object path including component"),
    propertyName: z.string().describe("Property name to write"),
    value: z.unknown().describe("Value to set — number, boolean, string (asset path), or object ({X,Y,Z})"),
  },
  async ({ objectPath, propertyName, value }) => {
    // Known asset-reference properties that silently fail via property write.
    // These must be set via function calls instead.
    const ASSET_REF_SETTERS: Record<string, { functionName: string; paramName: string }> = {
      "SkeletalMeshAsset": { functionName: "SetSkeletalMeshAsset", paramName: "NewMesh" },
      "SkeletalMesh":      { functionName: "SetSkeletalMeshAsset", paramName: "NewMesh" },
      "StaticMesh":        { functionName: "SetStaticMesh",        paramName: "NewMesh" },
      "AnimClass":         { functionName: "SetAnimInstanceClass",  paramName: "NewClass" },
      "PhysicsAsset":      { functionName: "SetPhysicsAsset",       paramName: "NewPhysicsAsset" },
      "Template":          { functionName: "SetTemplate",           paramName: "NewTemplate" },
    };

    const setter = ASSET_REF_SETTERS[propertyName];
    if (setter && typeof value === "string" && value.startsWith("/")) {
      // Auto-redirect to function call for asset references
      const callResult = await ueCall(objectPath, setter.functionName, { [setter.paramName]: value });
      if (!callResult.success) {
        return {
          content: [{ type: "text", text: JSON.stringify({
            success: false,
            error: callResult.error,
            note: `Auto-redirected to ${setter.functionName}() because ${propertyName} cannot be set via property write.`,
          }, null, 2) }],
          isError: true,
        };
      }
      // Verify with read-back
      const verify = await ueProperty(objectPath, propertyName, "READ_ACCESS");
      return {
        content: [{ type: "text", text: JSON.stringify({
          success: true,
          note: `Set via ${setter.functionName}() — property writes silently fail for asset references.`,
          verified: verify.success ? verify.data : undefined,
        }, null, 2) }],
      };
    }

    // Standard property write
    const propertyValue = { [propertyName]: value };
    const result = await ueProperty(objectPath, propertyName, "WRITE_ACCESS", propertyValue);

    if (!result.success) {
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
        isError: true,
      };
    }

    // Read-back verification: detect silent write failures
    const verify = await ueProperty(objectPath, propertyName, "READ_ACCESS");
    if (verify.success) {
      const readBack = verify.data as Record<string, unknown>;
      const actualValue = readBack?.[propertyName];

      // Compare — check if the value actually changed
      if (actualValue !== undefined && actualValue !== value) {
        // For numbers, allow small floating point differences
        const numVal = Number(value);
        const numActual = Number(actualValue);
        if (!isNaN(numVal) && !isNaN(numActual) && Math.abs(numVal - numActual) < 0.001) {
          // Close enough — consider it a success
        } else {
          return {
            content: [{ type: "text", text: JSON.stringify({
              success: false,
              error: `Property write silently failed — value is still ${JSON.stringify(actualValue)}, not ${JSON.stringify(value)}.`,
              hint: `UE Remote Control silently rejects writes on some properties. Try using unreal_engine_call with a setter function (e.g. SetMaterial, SetSkeletalMeshAsset) or set this on the Blueprint CDO instead.`,
              attempted: { objectPath, propertyName, value },
              actual: actualValue,
            }, null, 2) }],
            isError: true,
          };
        }
      }
    }

    return {
      content: [{ type: "text", text: JSON.stringify({ ...result, verified: verify.success ? verify.data : undefined }, null, 2) }],
      isError: !result.success,
    };
  }
);

// ── TOOL: unreal_verify_asset ─────────────────────────────────────────

server.tool(
  "unreal_verify_asset",
  `Verify that an asset exists in the Unreal project. ALWAYS call this after creating an asset to confirm it was created successfully before building on it. This prevents cascading failures from silent errors.`,
  {
    assetPath: z.string().describe("Asset path to verify, e.g. /Game/Blueprints/BP_Enemy"),
  },
  async ({ assetPath }) => {
    // Use the engine's DoesAssetExist
    const existsResult = await ueCall(
      "/Script/EditorScriptingUtilities.Default__EditorAssetLibrary",
      "DoesAssetExist",
      { AssetPath: assetPath }
    );

    if (!existsResult.success) {
      return {
        content: [{ type: "text", text: JSON.stringify({ success: false, error: existsResult.error }) }],
        isError: true,
      };
    }

    const exists = (existsResult.data as Record<string, unknown>)?.ReturnValue === true;

    if (!exists) {
      return {
        content: [{
          type: "text",
          text: JSON.stringify({
            success: true,
            exists: false,
            assetPath,
            message: "Asset does NOT exist. The creation likely failed — check your parameters and try again.",
          }, null, 2),
        }],
      };
    }

    // Also get the asset class
    const classResult = await ueCall(
      DOMAIN_OBJECT_PATHS.asset,
      "GetAssetClass",
      { AssetPath: assetPath }
    );

    const assetClass = classResult.success ? (classResult.data as Record<string, unknown>)?.ReturnValue : "unknown";

    return {
      content: [{
        type: "text",
        text: JSON.stringify({
          success: true,
          exists: true,
          assetPath,
          assetClass,
          message: "Asset confirmed to exist.",
        }, null, 2),
      }],
    };
  }
);

// ── TOOL: unreal_discover ─────────────────────────────────────────────

server.tool(
  "unreal_discover",
  `Discover available commands, functions, and properties in UnrealCLI.

Modes:
1. List all domains: leave domain empty
2. List commands in a domain: set domain (e.g. "blueprint", "material")
3. List functions on a UObject class: set objectPath (e.g. "/Script/Engine.Character")
4. Describe properties of a UObject: set objectPath and set describeProperties=true
5. Find assets in the project: set searchQuery and/or classFilter`,
  {
    domain: z.string().optional().describe("Domain to list commands for (e.g. blueprint, material, animation)"),
    objectPath: z.string().optional().describe("UObject path to discover functions/properties on"),
    describeProperties: z.boolean().default(false).describe("If true with objectPath, describe properties instead of functions"),
    searchQuery: z.string().optional().describe("Search for assets by name"),
    classFilter: z.string().optional().describe("Filter assets by class (e.g. AnimSequence, SkeletalMesh, Material, Blueprint)"),
  },
  async ({ domain, objectPath, describeProperties, searchQuery, classFilter }) => {
    // Mode 5: Asset search
    if (searchQuery !== undefined || classFilter !== undefined) {
      const result = await ueCall(
        DOMAIN_OBJECT_PATHS.asset,
        "FindAssets",
        { SearchQuery: searchQuery ?? "", ClassFilter: classFilter ?? "" }
      );
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
      };
    }

    // Mode 3/4: Object introspection
    if (objectPath) {
      if (describeProperties) {
        const result = await ueCall(
          DOMAIN_OBJECT_PATHS.health,
          "DescribeObject",
          { ObjectPath: objectPath }
        );
        return {
          content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
          isError: !result.success,
        };
      }

      const result = await ueCall(
        DOMAIN_OBJECT_PATHS.health,
        "ListFunctionsOnObject",
        { ObjectPath: objectPath }
      );
      return {
        content: [{ type: "text", text: JSON.stringify(result, null, 2) }],
        isError: !result.success,
      };
    }

    // Mode 2: List commands in a domain
    if (domain) {
      const summary = getDomainSummary(domain);
      if (!summary) {
        return {
          content: [{ type: "text", text: `Unknown domain "${domain}". Available: ${getAllDomains().join(", ")}` }],
          isError: true,
        };
      }

      // Also include param details for each action
      const detailed: Record<string, { params: Record<string, string>; returns: string }> = {};
      for (const [key, spec] of Object.entries(registry)) {
        if (key.startsWith(domain + ".")) {
          const action = key.slice(domain.length + 1);
          const params: Record<string, string> = {};
          for (const [name, pSpec] of Object.entries(spec.params)) {
            params[name] = `${pSpec.type}${pSpec.default !== undefined ? ` (default: ${pSpec.default})` : ""}`;
          }
          detailed[action] = { params, returns: spec.returns };
        }
      }

      return {
        content: [{
          type: "text",
          text: JSON.stringify({
            domain,
            commandCount: Object.keys(detailed).length,
            commands: detailed,
          }, null, 2),
        }],
      };
    }

    // Mode 1: List all domains
    const domains = getAllDomains();
    const summary: Record<string, number> = {};
    for (const d of domains) {
      summary[d] = Object.keys(registry).filter(k => k.startsWith(d + ".")).length;
    }

    return {
      content: [{
        type: "text",
        text: JSON.stringify({
          totalCommands: Object.keys(registry).length,
          domains: summary,
          usage: "Call unreal_discover with a specific domain to see available commands and their parameters.",
        }, null, 2),
      }],
    };
  }
);

// ── TOOL: unreal_batch ────────────────────────────────────────────────

server.tool(
  "unreal_batch",
  `Execute multiple bridge commands in sequence. Stops on first failure.
Each operation is { domain, action, params }. Returns all results.

Use this for multi-step workflows where you need to chain several operations.
Results include the index so you can reference return values from earlier steps.

IMPORTANT: If any step fails, execution stops and you get partial results.`,
  {
    operations: z.array(z.object({
      domain: z.string(),
      action: z.string(),
      params: z.record(z.string(), z.unknown()).default({}),
    })).describe("Array of operations to execute in order"),
    transactional: z.boolean().default(false).describe("If true, wrap all operations in a UE transaction. On failure, all changes are undone."),
  },
  async ({ operations, transactional }) => {
    const results: Array<{ index: number; command: string; success: boolean; data?: unknown; error?: string }> = [];

    // Begin transaction if requested
    if (transactional) {
      await ueCall(DOMAIN_OBJECT_PATHS.health, "BeginTransaction", { Description: "Batch operation" }).catch(() => {});
    }

    for (let i = 0; i < operations.length; i++) {
      const op = operations[i];
      const key = `${op.domain}.${op.action}`;
      const spec = registry[key];

      if (!spec) {
        results.push({ index: i, command: key, success: false, error: `Unknown command "${key}"` });
        break;
      }

      const objectPath = DOMAIN_OBJECT_PATHS[op.domain];
      if (!objectPath) {
        results.push({ index: i, command: key, success: false, error: `No library for domain "${op.domain}"` });
        break;
      }

      const remoteParams: Record<string, unknown> = {};
      for (const [localName, paramSpec] of Object.entries(spec.params)) {
        remoteParams[paramSpec.remoteName] = coerceParam(op.params[localName], paramSpec);
      }

      const result = await ueCall(objectPath, spec.functionName, remoteParams);

      if (!result.success) {
        results.push({ index: i, command: key, success: false, error: result.error });
        break;
      }

      const raw = result.data as Record<string, unknown>;
      const rv = raw?.ReturnValue;

      // Check for silent failures
      if (spec.returns === "assetPath" && (rv === "" || rv === null)) {
        results.push({ index: i, command: key, success: false, error: "Returned empty asset path — operation failed in Unreal", data: raw });
        break;
      }

      results.push({ index: i, command: key, success: true, data: raw });
    }

    const allSuccess = results.length === operations.length && results.every(r => r.success);

    // End transaction
    if (transactional) {
      await ueCall(DOMAIN_OBJECT_PATHS.health, "EndTransaction", { bCancel: !allSuccess }).catch(() => {});
    }

    return {
      content: [{
        type: "text",
        text: JSON.stringify({
          success: allSuccess,
          completedCount: results.length,
          totalCount: operations.length,
          results,
          ...(transactional ? { transactional: true, undoOnFailure: !allSuccess } : {}),
        }, null, 2),
      }],
      isError: !allSuccess,
    };
  }
);

// ── TOOL: unreal_recipe ────────────────────────────────────────────────
// Execute pre-built multi-step workflows as a single call.

server.tool(
  "unreal_recipe",
  `Execute a pre-built recipe (multi-step workflow) as a single call.
Recipes handle all the chaining, error checking, and asset verification automatically.
This is the PREFERRED way to build complex systems. Use unreal_call only for individual tweaks after a recipe runs.

To see available recipes, call with just list=true.
Each recipe has required and optional inputs — check the recipe description for details.

Available recipes: ${[...recipes.keys()].join(", ") || "(none loaded)"}`,
  {
    recipeName: z.string().optional().describe("Name of the recipe to execute (e.g. weather_system, third_person_character, pbr_master_material, ai_enemy)"),
    inputs: z.record(z.string(), z.unknown()).default({}).describe("Input parameters for the recipe"),
    list: z.boolean().default(false).describe("If true, list all available recipes and their descriptions"),
  },
  async ({ recipeName, inputs, list }) => {
    if (list || !recipeName) {
      const listing: Record<string, { description: string; inputs: Array<{ name: string; type: string; description: string; required: boolean; default?: unknown }> }> = {};
      for (const [name, recipe] of recipes) {
        listing[name] = {
          description: recipe.description,
          inputs: recipe.inputs.map(i => ({
            name: i.name,
            type: i.type,
            description: i.description,
            required: i.required !== false,
            ...(i.default !== undefined ? { default: i.default } : {}),
          })),
        };
      }
      return {
        content: [{
          type: "text",
          text: JSON.stringify({
            availableRecipes: listing,
            usage: 'Call unreal_recipe with recipeName="weather_system" and inputs={packagePath:"/Game/Weather"} to execute.',
          }, null, 2),
        }],
      };
    }

    const recipe = recipes.get(recipeName);
    if (!recipe) {
      return {
        content: [{
          type: "text",
          text: JSON.stringify({
            success: false,
            error: `Unknown recipe "${recipeName}"`,
            available: [...recipes.keys()],
          }),
        }],
        isError: true,
      };
    }

    const result = await executeRecipe(
      recipe,
      { ...inputs },
      ueCall,
      ueProperty,
      DOMAIN_OBJECT_PATHS,
      registry,
    );

    return {
      content: [{
        type: "text",
        text: JSON.stringify(result, null, 2),
      }],
      isError: !result.success,
    };
  }
);

// ── Tool 9: unreal_editor ─────────────────────────────────────────────

server.tool(
  "unreal_editor",
  `Manage the Unreal Editor process. Use this to check if UE is running, shut it down for recompilation, or launch it.

Actions:
- status: Check if UE is running and responding. Returns {running, pid, responding}.
- shutdown: Close UE gracefully (clears dirty flags, no save prompts). Falls back to force kill after 15s. Use this BEFORE recompiling C++ code — Live Coding blocks UnrealBuildTool.
- launch: Start UE with a .uproject file. Requires UE_EDITOR_PATH env var. Returns immediately (UE takes time to boot).
- restart: Shutdown + launch in sequence. Waits for shutdown to complete before launching.

After shutdown, confirm status shows running=false before building.
After launch/restart, poll status until responding=true before sending commands.`,
  {
    action: z.enum(["status", "shutdown", "launch", "restart"]).describe("Action to perform"),
    projectPath: z.string().optional().describe("Path to .uproject file (required for launch/restart)"),
    forceKill: z.boolean().default(false).describe("If true, skip graceful shutdown and force kill immediately"),
  },
  async ({ action, projectPath, forceKill }) => {
    const respond = (obj: Record<string, unknown>, isError = false) => ({
      content: [{ type: "text" as const, text: JSON.stringify(obj, null, 2) }],
      isError,
    });

    switch (action) {
      case "status": {
        const proc = await findUEProcess();
        const responding = proc ? await checkConnection() : false;
        return respond({
          running: proc !== null,
          pid: proc?.pid ?? null,
          responding,
          message: !proc
            ? "Unreal Editor is not running."
            : responding
              ? "Unreal Editor is running and responding."
              : "Unreal Editor process found but not responding on HTTP port. It may still be loading, or a dialog may be blocking it.",
        });
      }

      case "shutdown": {
        const proc = await findUEProcess();
        if (!proc) return respond({ success: true, message: "Unreal Editor is not running." });

        if (!forceKill) {
          // Try graceful close via Remote Control
          try {
            await ueCall(
              "/Script/UCLIBridge.Default__UCLIBridgeLibrary",
              "RequestEditorClose",
              {}
            );
          } catch { /* ignore — may already be unresponsive */ }

          const exited = await waitForExit(15000);
          if (exited) {
            return respond({ success: true, message: "Unreal Editor closed gracefully." });
          }
        }

        // Force kill
        await killUEProcess(true);
        const exited = await waitForExit(5000);
        return respond({
          success: exited,
          message: exited ? "Unreal Editor force-killed." : "Failed to kill Unreal Editor process.",
        }, !exited);
      }

      case "launch": {
        if (!projectPath) {
          return respond({ success: false, message: "projectPath is required for launch." }, true);
        }
        const result = await launchUE(projectPath);
        return respond(result, !result.success);
      }

      case "restart": {
        if (!projectPath) {
          return respond({ success: false, message: "projectPath is required for restart." }, true);
        }

        // Shutdown first
        const proc = await findUEProcess();
        if (proc) {
          if (!forceKill) {
            try {
              await ueCall("/Script/UCLIBridge.Default__UCLIBridgeLibrary", "RequestEditorClose", {});
            } catch { /* ignore */ }
            await waitForExit(15000);
          }
          if (await findUEProcess()) {
            await killUEProcess(true);
            await waitForExit(5000);
          }
          if (await findUEProcess()) {
            return respond({ success: false, message: "Could not shut down Unreal Editor." }, true);
          }
        }

        // Launch
        const result = await launchUE(projectPath);
        return respond({
          ...result,
          message: result.success
            ? `Restarted. ${result.message}`
            : result.message,
        }, !result.success);
      }
    }
  }
);

// ── PROMPT: workflow_guide ─────────────────────────────────────────────

server.prompt(
  "unreal_workflow_guide",
  "Essential patterns for building multi-step systems in Unreal via UnrealCLI. Read this before starting complex tasks.",
  () => ({
    messages: [{
      role: "user",
      content: {
        type: "text",
        text: `# UnrealCLI Workflow Guide

## FIRST: CHECK IF THERE'S A RECIPE
Before chaining individual calls, check if a recipe exists for your task:
  unreal_recipe(list=true)
Recipes handle all chaining, verification, and error recovery automatically.
Available: weather_system, third_person_character, pbr_master_material, ai_enemy

## GOLDEN RULES (when building manually)
1. ALWAYS verify assets exist after creating them (unreal_verify_asset)
2. Save return values — assetPaths, nodeIds, trackIds feed into subsequent calls
3. Compile blueprints/materials ONCE at the end, not after every change
4. For Blueprint component defaults, use CDO path with COLON: /Game/Path/BP.Default__BP_C:ComponentName

## WEATHER SYSTEM EXAMPLE (exactly what you'd build)

### Step 1: Create the Weather Controller Blueprint
unreal_call: domain=blueprint, action=create_blueprint, params={packagePath:"/Game/Weather", name:"BP_WeatherController", parentClass:"Actor"}
→ Save assetPath as $BP

### Step 2: Add variables for each weather preset parameter
unreal_call: domain=blueprint, action=add_variable, params={blueprintPath:$BP, varName:"SunIntensity", varType:"float"}
unreal_call: domain=blueprint, action=add_variable, params={blueprintPath:$BP, varName:"FogDensity", varType:"float"}
unreal_call: domain=blueprint, action=add_variable, params={blueprintPath:$BP, varName:"CloudCoverage", varType:"float"}
unreal_call: domain=blueprint, action=add_variable, params={blueprintPath:$BP, varName:"RainIntensity", varType:"float"}
unreal_call: domain=blueprint, action=add_variable, params={blueprintPath:$BP, varName:"BlendAlpha", varType:"float"}
unreal_call: domain=blueprint, action=add_variable, params={blueprintPath:$BP, varName:"BlendSpeed", varType:"float"}

### Step 3: Set default values
unreal_call: domain=blueprint, action=set_variable_default_value, params={blueprintPath:$BP, variableName:"SunIntensity", defaultValue:"5.0"}
unreal_call: domain=blueprint, action=set_variable_default_value, params={blueprintPath:$BP, variableName:"BlendSpeed", defaultValue:"2.0"}

### Step 4: Add PostProcess + DirectionalLight components
unreal_call: domain=blueprint, action=add_blueprint_component, params={blueprintPath:$BP, componentClass:"PostProcessComponent", componentName:"PostProcess", attachToComponent:""}
unreal_call: domain=blueprint, action=add_blueprint_component, params={blueprintPath:$BP, componentClass:"ExponentialHeightFogComponent", componentName:"Fog", attachToComponent:""}

### Step 5: Configure component defaults via CDO path
unreal_write_property: objectPath="/Game/Weather/BP_WeatherController.Default__BP_WeatherController_C:Fog", propertyName="FogDensity", value=0.02
unreal_write_property: objectPath="/Game/Weather/BP_WeatherController.Default__BP_WeatherController_C:PostProcess", propertyName="bEnabled", value=true

### Step 6: Create Material Parameter Collection for global weather params
unreal_engine_call: objectPath="/Script/Engine.Default__KismetMaterialLibrary", functionName="CreateMPC", parameters={...}
(Or create materials for each weather state using unreal_call with material domain)

### Step 7: Create preset Data Table
unreal_call: domain=data, action=create_data_table, params={packagePath:"/Game/Weather", name:"DT_WeatherPresets", rowStructPath:""}
(Add rows for Sunny, Cloudy, Rainy, Stormy, Foggy)

### Step 8: Compile at the end
unreal_call: domain=blueprint, action=compile_blueprint, params={blueprintPath:$BP}

### Step 9: Spawn into level
unreal_call: domain=level, action=spawn_actor (if available) or use engine call

## MATERIAL CREATION PATTERN
1. create_material → save $MAT path
2. add_scalar_parameter / add_vector_parameter / add_texture_parameter → save $EXPR names
3. add_expression (for math nodes like Lerp, Multiply)
4. connect_expression (wire nodes together: fromExpr=$EXPR, toInput="BaseColor")
5. compile_material ONCE at the end

## SEQUENCER PATTERN
1. create_level_sequence → save $SEQ path
2. set_playback_range on $SEQ
3. add_binding_track (needs an actor placed in level) → save $BINDING guid
4. add_transform_section on $BINDING → save $TRACK guid
5. add_keyframe on $TRACK at different times
6. Repeat for camera cuts, audio, events

## ANIMATION PATTERN
1. Find skeleton: unreal_discover with classFilter="Skeleton"
2. create_anim_montage with that skeleton → save $MONTAGE
3. add_montage_section for each phase (WindUp, Strike, Recovery)
4. set_montage_section to link sections in order
5. add_anim_notify / add_anim_notify_state for events

## DEBUGGING FAILURES
- Empty assetPath returned? The input paths are wrong or the asset type is invalid.
- Command returns false? Check parameter spelling (exact match required).
- "Connection failed"? Unreal isn't running or Remote Control plugin isn't enabled.
- Use unreal_discover with objectPath to find valid function/property names.
- Use unreal_discover with searchQuery/classFilter to find existing assets to reference.`
      }
    }]
  })
);

// ── Start server ──────────────────────────────────────────────────────

async function main() {
  const transport = new StdioServerTransport();
  await server.connect(transport);
  console.error(`UnrealCLI MCP server running (UE at ${BASE_URL})`);
}

main().catch((err) => {
  console.error("Fatal:", err);
  process.exit(1);
});
