/**
 * Recipe Engine
 *
 * Executes multi-step workflows defined as JSON recipes.
 * Each step can reference return values from previous steps via $stepN.field syntax.
 * Asset creation steps auto-verify. Stops on first failure with clear diagnostics.
 */

export interface RecipeParam {
  name: string;
  type: "string" | "int" | "float" | "bool";
  description: string;
  default?: string | number | boolean;
  required?: boolean;
}

export interface RecipeStep {
  /** Human-readable label for this step */
  label: string;
  /** "bridge" = unreal_call, "engine" = unreal_engine_call, "property_write" = unreal_write_property, "property_read" = unreal_read_property */
  type: "bridge" | "engine" | "property_write" | "property_read";
  /** For bridge calls */
  domain?: string;
  action?: string;
  /** For engine calls */
  objectPath?: string;
  functionName?: string;
  /** For property calls */
  propertyName?: string;
  access?: "READ_ACCESS" | "WRITE_ACCESS";
  /** Parameters — values can contain $input.paramName or $stepN.field interpolation */
  params: Record<string, unknown>;
  /** If true, verify asset exists after creation (auto-set for assetPath returns) */
  verify?: boolean;
  /** If true, failure of this step is non-fatal */
  optional?: boolean;
  /** Store result under this key for later reference (default: stepN) */
  as?: string;
}

export interface Recipe {
  name: string;
  description: string;
  inputs: RecipeParam[];
  steps: RecipeStep[];
  /** What to return to the caller */
  outputs?: Record<string, string>; // key → $stepN.field
  /** If true (default), wrap execution in a UE transaction for undo support */
  transactional?: boolean;
}

export interface RecipeResult {
  success: boolean;
  recipeName: string;
  completedSteps: number;
  totalSteps: number;
  stepResults: StepResult[];
  outputs?: Record<string, unknown>;
  error?: string;
}

export interface StepResult {
  index: number;
  label: string;
  success: boolean;
  data?: Record<string, unknown>;
  error?: string;
  verified?: boolean;
}

type UeCallFn = (objectPath: string, functionName: string, parameters: Record<string, unknown>) => Promise<{ success: boolean; data: unknown; error?: string }>;
type UePropertyFn = (objectPath: string, propertyName: string, access: "READ_ACCESS" | "WRITE_ACCESS", propertyValue?: unknown) => Promise<{ success: boolean; data: unknown; error?: string }>;

/**
 * Interpolate $input.xxx and $stepN.field (or $alias.field) references in a value.
 */
function interpolate(
  value: unknown,
  inputs: Record<string, unknown>,
  stepData: Map<string, Record<string, unknown>>,
): unknown {
  if (typeof value !== "string") return value;

  // Check if the entire string is a single reference (preserve type)
  const fullRefMatch = value.match(/^\$(\w+)\.(\w+)$/);
  if (fullRefMatch) {
    const [, source, field] = fullRefMatch;
    if (source === "input") {
      return inputs[field!];
    }
    const data = stepData.get(source!);
    if (data) return data[field!];
    return value; // unresolved
  }

  // Otherwise do string interpolation for embedded references
  return value.replace(/\$(\w+)\.(\w+)/g, (match, source: string, field: string) => {
    if (source === "input") {
      return String(inputs[field] ?? match);
    }
    const data = stepData.get(source);
    if (data) return String(data[field] ?? match);
    return match;
  });
}

function interpolateParams(
  params: Record<string, unknown>,
  inputs: Record<string, unknown>,
  stepData: Map<string, Record<string, unknown>>,
): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const [key, value] of Object.entries(params)) {
    if (typeof value === "object" && value !== null && !Array.isArray(value)) {
      result[key] = interpolateParams(value as Record<string, unknown>, inputs, stepData);
    } else {
      result[key] = interpolate(value, inputs, stepData);
    }
  }
  return result;
}

/**
 * Execute a recipe with the given inputs.
 */
export async function executeRecipe(
  recipe: Recipe,
  inputs: Record<string, unknown>,
  ueCall: UeCallFn,
  ueProperty: UePropertyFn,
  domainPaths: Record<string, string>,
  registry: Record<string, { functionName: string; returns: string; params: Record<string, { remoteName: string; type: string; default?: unknown }> }>,
): Promise<RecipeResult> {
  // Validate required inputs
  for (const param of recipe.inputs) {
    if (param.required !== false && inputs[param.name] === undefined && param.default === undefined) {
      return {
        success: false,
        recipeName: recipe.name,
        completedSteps: 0,
        totalSteps: recipe.steps.length,
        stepResults: [],
        error: `Missing required input: "${param.name}" — ${param.description}`,
      };
    }
    // Apply defaults
    if (inputs[param.name] === undefined && param.default !== undefined) {
      inputs[param.name] = param.default;
    }
  }

  const stepData = new Map<string, Record<string, unknown>>();
  const stepResults: StepResult[] = [];
  const useTransaction = recipe.transactional !== false;

  // Begin transaction for undo support
  if (useTransaction && domainPaths.health) {
    await ueCall(domainPaths.health, "BeginTransaction", { Description: `Recipe: ${recipe.name}` }).catch(() => {});
  }

  for (let i = 0; i < recipe.steps.length; i++) {
    const step = recipe.steps[i];
    const alias = step.as ?? `step${i}`;
    const resolvedParams = interpolateParams(step.params, inputs, stepData);

    let result: { success: boolean; data: unknown; error?: string };
    let returnedAssetPath: string | undefined;

    try {
      switch (step.type) {
        case "bridge": {
          const key = `${step.domain}.${step.action}`;
          const spec = registry[key];
          if (!spec) {
            result = { success: false, data: null, error: `Unknown command "${key}"` };
            break;
          }

          const objectPath = domainPaths[step.domain!];
          if (!objectPath) {
            result = { success: false, data: null, error: `No library for domain "${step.domain}"` };
            break;
          }

          // Map to remote params
          const remoteParams: Record<string, unknown> = {};
          for (const [localName, paramSpec] of Object.entries(spec.params)) {
            const val = resolvedParams[localName];
            remoteParams[paramSpec.remoteName] = val ?? paramSpec.default ?? "";
          }

          result = await ueCall(objectPath, spec.functionName, remoteParams);

          // Unwrap structured envelope if ReturnValue is a JSON string like {"ok":true,"value":"..."}
          if (result.success) {
            const raw = result.data as Record<string, unknown>;
            let rv = raw?.ReturnValue;

            // Unwrap structured envelope from C++ bridge
            if (typeof rv === "string") {
              try {
                const parsed = JSON.parse(rv);
                if (parsed && typeof parsed === "object" && typeof parsed.ok === "boolean") {
                  if (parsed.ok === false) {
                    result = { success: false, data: raw, error: parsed.error || "Command failed" };
                    break;
                  }
                  rv = parsed.value;
                }
              } catch { /* not JSON, use raw value */ }
            }

            // Check for silent failures on asset creation
            if (spec.returns === "assetPath") {
              if (!rv || rv === "") {
                result = { success: false, data: raw, error: `Returned empty asset path — creation failed. Check that all input paths are valid.` };
              } else {
                returnedAssetPath = String(rv);
              }
            }
            // Check for bool failures
            if (spec.returns === "bool") {
              if (rv === false || rv === "false") {
                result = { success: false, data: raw, error: `Command returned false — operation failed.` };
              }
            }
          }
          break;
        }

        case "engine": {
          const objPath = interpolate(step.objectPath, inputs, stepData) as string;
          const funcName = interpolate(step.functionName, inputs, stepData) as string;
          result = await ueCall(objPath, funcName, resolvedParams);
          break;
        }

        case "property_write": {
          const objPath = interpolate(step.objectPath ?? resolvedParams.objectPath, inputs, stepData) as string;
          const propName = interpolate(step.propertyName ?? resolvedParams.propertyName, inputs, stepData) as string;
          const propValue = { [propName]: resolvedParams.value ?? resolvedParams.propertyValue };
          result = await ueProperty(objPath, propName, "WRITE_ACCESS", propValue);
          break;
        }

        case "property_read": {
          const objPath = interpolate(step.objectPath ?? resolvedParams.objectPath, inputs, stepData) as string;
          const propName = interpolate(step.propertyName ?? resolvedParams.propertyName, inputs, stepData) as string;
          result = await ueProperty(objPath, propName, "READ_ACCESS");
          break;
        }

        default:
          result = { success: false, data: null, error: `Unknown step type "${step.type}"` };
      }
    } catch (err) {
      result = { success: false, data: null, error: err instanceof Error ? err.message : String(err) };
    }

    // Extract useful fields from the raw response
    const raw = result.data as Record<string, unknown> | null;
    const stepOutput: Record<string, unknown> = {};
    if (raw) {
      let rv = raw.ReturnValue;
      // Unwrap structured envelope for stepData storage
      if (typeof rv === "string") {
        try {
          const parsed = JSON.parse(rv);
          if (parsed && typeof parsed === "object" && typeof parsed.ok === "boolean" && parsed.ok) {
            rv = parsed.value;
          }
        } catch { /* not JSON */ }
      }
      if (rv !== undefined) {
        stepOutput.returnValue = rv;
        // Common aliases
        if (returnedAssetPath) stepOutput.assetPath = returnedAssetPath;
        if (typeof rv === "string" && rv.length > 0) {
          stepOutput.id = rv; // GUID or path
        }
      }
      stepOutput.raw = raw;
    }
    stepData.set(alias, stepOutput);

    const stepResult: StepResult = {
      index: i,
      label: step.label,
      success: result.success,
    };

    if (result.success) {
      stepResult.data = stepOutput;

      // Auto-verify asset creation
      if (returnedAssetPath && step.verify !== false) {
        const verifyResult = await ueCall(
          "/Script/EditorScriptingUtilities.Default__EditorAssetLibrary",
          "DoesAssetExist",
          { AssetPath: returnedAssetPath }
        );
        const exists = verifyResult.success && (verifyResult.data as Record<string, unknown>)?.ReturnValue === true;
        stepResult.verified = exists;
        if (!exists) {
          stepResult.success = false;
          stepResult.error = `Asset "${returnedAssetPath}" was returned but does not exist — creation silently failed.`;
        }
      }
    } else {
      stepResult.error = result.error;
    }

    stepResults.push(stepResult);

    if (!stepResult.success && !step.optional) {
      // Cancel transaction on failure (undo all changes)
      if (useTransaction && domainPaths.health) {
        await ueCall(domainPaths.health, "EndTransaction", { bCancel: true }).catch(() => {});
      }

      // Build output map even on failure (partial results)
      const outputs = recipe.outputs ? resolveOutputs(recipe.outputs, inputs, stepData) : undefined;
      return {
        success: false,
        recipeName: recipe.name,
        completedSteps: i,
        totalSteps: recipe.steps.length,
        stepResults,
        outputs,
        error: `Step ${i} "${step.label}" failed: ${stepResult.error}`,
      };
    }
  }

  // Commit transaction on success
  if (useTransaction && domainPaths.health) {
    await ueCall(domainPaths.health, "EndTransaction", { bCancel: false }).catch(() => {});
  }

  const outputs = recipe.outputs ? resolveOutputs(recipe.outputs, inputs, stepData) : undefined;

  return {
    success: true,
    recipeName: recipe.name,
    completedSteps: recipe.steps.length,
    totalSteps: recipe.steps.length,
    stepResults,
    outputs,
  };
}

function resolveOutputs(
  outputDefs: Record<string, string>,
  inputs: Record<string, unknown>,
  stepData: Map<string, Record<string, unknown>>,
): Record<string, unknown> {
  const result: Record<string, unknown> = {};
  for (const [key, ref] of Object.entries(outputDefs)) {
    result[key] = interpolate(ref, inputs, stepData);
  }
  return result;
}
