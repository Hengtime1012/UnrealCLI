import { describe, it, expect, vi } from "vitest";
import { executeRecipe, type Recipe } from "../src/recipe-engine.js";

// ── Test helpers ──────────────────────────────────────────────────────

const DOMAIN_PATHS: Record<string, string> = {
  blueprint: "/Script/UCLIBridge.Default__UCLIBlueprintLibrary",
  material: "/Script/UCLIBridge.Default__UCLIMaterialLibrary",
  asset: "/Script/UCLIBridge.Default__UCLIAssetLibrary",
};

const MOCK_REGISTRY: Record<string, { functionName: string; returns: string; params: Record<string, { remoteName: string; type: string; default?: unknown }> }> = {
  "blueprint.create_blueprint": {
    functionName: "CreateBlueprint",
    returns: "assetPath",
    params: {
      packagePath: { remoteName: "PackagePath", type: "string" },
      name: { remoteName: "Name", type: "string" },
      parentClass: { remoteName: "ParentClass", type: "string" },
    },
  },
  "blueprint.add_variable": {
    functionName: "AddVariable",
    returns: "bool",
    params: {
      blueprintPath: { remoteName: "BlueprintPath", type: "string" },
      varName: { remoteName: "VarName", type: "string" },
      varType: { remoteName: "VarType", type: "string" },
    },
  },
  "blueprint.compile_blueprint": {
    functionName: "CompileBlueprint",
    returns: "compilationResult",
    params: {
      blueprintPath: { remoteName: "BlueprintPath", type: "string" },
    },
  },
  "material.create_material": {
    functionName: "CreateMaterial",
    returns: "assetPath",
    params: {
      packagePath: { remoteName: "PackagePath", type: "string" },
      name: { remoteName: "Name", type: "string" },
    },
  },
};

function makeUeCall(responses: Array<{ success: boolean; data: unknown; error?: string }>) {
  let callIndex = 0;
  return vi.fn(async () => {
    const resp = responses[callIndex] ?? { success: false, data: null, error: "No more mock responses" };
    callIndex++;
    return resp;
  });
}

function makeUeProperty(responses: Array<{ success: boolean; data: unknown; error?: string }>) {
  let callIndex = 0;
  return vi.fn(async () => {
    const resp = responses[callIndex] ?? { success: false, data: null, error: "No more mock responses" };
    callIndex++;
    return resp;
  });
}

// ── Tests ─────────────────────────────────────────────────────────────

describe("Recipe Engine", () => {
  describe("interpolation", () => {
    it("resolves $input.xxx references", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [{ name: "pkgPath", type: "string", description: "path" }],
        steps: [{
          label: "Create BP",
          type: "bridge",
          domain: "blueprint",
          action: "create_blueprint",
          params: { packagePath: "$input.pkgPath", name: "TestBP", parentClass: "Actor" },
          as: "bp",
        }],
      };

      const ueCall = makeUeCall([
        { success: true, data: { ReturnValue: "/Game/Test/TestBP.TestBP" } },
        // verify call
        { success: true, data: { ReturnValue: true } },
      ]);

      const result = await executeRecipe(recipe, { pkgPath: "/Game/Test" }, ueCall, makeUeProperty([]), DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(true);
      // Check the call was made with resolved param
      expect(ueCall).toHaveBeenCalledWith(
        DOMAIN_PATHS.blueprint,
        "CreateBlueprint",
        expect.objectContaining({ PackagePath: "/Game/Test" })
      );
    });

    it("resolves $stepAlias.field references across steps", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [],
        steps: [
          {
            label: "Create BP",
            type: "bridge",
            domain: "blueprint",
            action: "create_blueprint",
            params: { packagePath: "/Game", name: "BP_Test", parentClass: "Actor" },
            as: "bp",
          },
          {
            label: "Add var",
            type: "bridge",
            domain: "blueprint",
            action: "add_variable",
            params: { blueprintPath: "$bp.assetPath", varName: "Health", varType: "float" },
          },
        ],
      };

      const ueCall = makeUeCall([
        { success: true, data: { ReturnValue: "/Game/BP_Test.BP_Test" } },
        // verify asset
        { success: true, data: { ReturnValue: true } },
        // add_variable
        { success: true, data: { ReturnValue: true } },
      ]);

      const result = await executeRecipe(recipe, {}, ueCall, makeUeProperty([]), DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(true);
      expect(result.completedSteps).toBe(2);
      // Second call should have the resolved blueprint path
      expect(ueCall).toHaveBeenNthCalledWith(
        3, // 1=create, 2=verify, 3=add_variable
        DOMAIN_PATHS.blueprint,
        "AddVariable",
        expect.objectContaining({ BlueprintPath: "/Game/BP_Test.BP_Test" })
      );
    });
  });

  describe("error handling", () => {
    it("stops on first failure and reports which step failed", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [],
        steps: [
          {
            label: "Create BP",
            type: "bridge",
            domain: "blueprint",
            action: "create_blueprint",
            params: { packagePath: "/Game", name: "BP", parentClass: "Actor" },
            as: "bp",
          },
          {
            label: "Add var (will fail)",
            type: "bridge",
            domain: "blueprint",
            action: "add_variable",
            params: { blueprintPath: "$bp.assetPath", varName: "X", varType: "float" },
          },
          {
            label: "Should never run",
            type: "bridge",
            domain: "blueprint",
            action: "compile_blueprint",
            params: { blueprintPath: "$bp.assetPath" },
          },
        ],
      };

      const ueCall = makeUeCall([
        { success: true, data: { ReturnValue: "/Game/BP.BP" } },
        { success: true, data: { ReturnValue: true } }, // verify
        { success: true, data: { ReturnValue: false } }, // add_variable returns false = failure
      ]);

      const result = await executeRecipe(recipe, {}, ueCall, makeUeProperty([]), DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(false);
      expect(result.completedSteps).toBe(1); // stopped at step 1
      expect(result.totalSteps).toBe(3);
      expect(result.error).toContain("Add var (will fail)");
      expect(result.stepResults).toHaveLength(2);
    });

    it("detects empty assetPath as failure", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [],
        steps: [{
          label: "Create material (fails silently)",
          type: "bridge",
          domain: "material",
          action: "create_material",
          params: { packagePath: "/Game", name: "M_Bad" },
        }],
      };

      const ueCall = makeUeCall([
        { success: true, data: { ReturnValue: "" } }, // empty = silent failure
      ]);

      const result = await executeRecipe(recipe, {}, ueCall, makeUeProperty([]), DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(false);
      expect(result.error).toContain("empty asset path");
    });

    it("skips optional steps on failure", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [],
        steps: [
          {
            label: "Create BP",
            type: "bridge",
            domain: "blueprint",
            action: "create_blueprint",
            params: { packagePath: "/Game", name: "BP", parentClass: "Actor" },
            as: "bp",
          },
          {
            label: "Optional step (fails)",
            type: "bridge",
            domain: "blueprint",
            action: "add_variable",
            params: { blueprintPath: "$bp.assetPath", varName: "X", varType: "float" },
            optional: true,
          },
          {
            label: "Compile (should still run)",
            type: "bridge",
            domain: "blueprint",
            action: "compile_blueprint",
            params: { blueprintPath: "$bp.assetPath" },
            as: "compile",
          },
        ],
      };

      const ueCall = makeUeCall([
        { success: true, data: { ReturnValue: "/Game/BP.BP" } },
        { success: true, data: { ReturnValue: true } }, // verify
        { success: true, data: { ReturnValue: false } }, // optional fails
        { success: true, data: { ReturnValue: { Success: true } } }, // compile
      ]);

      const result = await executeRecipe(recipe, {}, ueCall, makeUeProperty([]), DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(true);
      expect(result.completedSteps).toBe(3);
      expect(result.stepResults[1].success).toBe(false); // optional step failed
      expect(result.stepResults[2].success).toBe(true);  // compile ran
    });
  });

  describe("input validation", () => {
    it("rejects missing required inputs", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [{ name: "requiredParam", type: "string", description: "must provide" }],
        steps: [],
      };

      const result = await executeRecipe(recipe, {}, makeUeCall([]), makeUeProperty([]), DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(false);
      expect(result.error).toContain("requiredParam");
    });

    it("applies default input values", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [{ name: "pkg", type: "string", description: "path", default: "/Game/Default" }],
        steps: [{
          label: "Create",
          type: "bridge",
          domain: "blueprint",
          action: "create_blueprint",
          params: { packagePath: "$input.pkg", name: "BP", parentClass: "Actor" },
        }],
      };

      const ueCall = makeUeCall([
        { success: true, data: { ReturnValue: "/Game/Default/BP.BP" } },
        { success: true, data: { ReturnValue: true } }, // verify
      ]);

      const result = await executeRecipe(recipe, {}, ueCall, makeUeProperty([]), DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(true);
      expect(ueCall).toHaveBeenCalledWith(
        DOMAIN_PATHS.blueprint,
        "CreateBlueprint",
        expect.objectContaining({ PackagePath: "/Game/Default" })
      );
    });
  });

  describe("unknown commands", () => {
    it("fails with a clear error for unknown domain.action", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [],
        steps: [{
          label: "Bad command",
          type: "bridge",
          domain: "blueprint",
          action: "nonexistent_action",
          params: {},
        }],
      };

      const result = await executeRecipe(recipe, {}, makeUeCall([]), makeUeProperty([]), DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(false);
      expect(result.error).toContain("Unknown command");
    });
  });

  describe("outputs", () => {
    it("resolves output references from step data", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [],
        steps: [{
          label: "Create BP",
          type: "bridge",
          domain: "blueprint",
          action: "create_blueprint",
          params: { packagePath: "/Game", name: "BP", parentClass: "Actor" },
          as: "bp",
        }],
        outputs: {
          blueprintPath: "$bp.assetPath",
        },
      };

      const ueCall = makeUeCall([
        { success: true, data: { ReturnValue: "/Game/BP.BP" } },
        { success: true, data: { ReturnValue: true } }, // verify
      ]);

      const result = await executeRecipe(recipe, {}, ueCall, makeUeProperty([]), DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(true);
      expect(result.outputs?.blueprintPath).toBe("/Game/BP.BP");
    });
  });

  describe("property steps", () => {
    it("executes property_write steps with interpolation", async () => {
      const recipe: Recipe = {
        name: "test",
        description: "test",
        inputs: [],
        steps: [
          {
            label: "Create BP",
            type: "bridge",
            domain: "blueprint",
            action: "create_blueprint",
            params: { packagePath: "/Game", name: "BP", parentClass: "Actor" },
            as: "bp",
          },
          {
            label: "Set property",
            type: "property_write",
            objectPath: "$bp.assetPath",
            propertyName: "TargetArmLength",
            params: { value: 300 },
          },
        ],
      };

      const ueCall = makeUeCall([
        { success: true, data: { ReturnValue: "/Game/BP.BP" } },
        { success: true, data: { ReturnValue: true } }, // verify
      ]);
      const ueProp = makeUeProperty([
        { success: true, data: {} },
      ]);

      const result = await executeRecipe(recipe, {}, ueCall, ueProp, DOMAIN_PATHS, MOCK_REGISTRY);

      expect(result.success).toBe(true);
      expect(ueProp).toHaveBeenCalledWith(
        "/Game/BP.BP",
        "TargetArmLength",
        "WRITE_ACCESS",
        expect.objectContaining({ TargetArmLength: 300 })
      );
    });
  });
});
