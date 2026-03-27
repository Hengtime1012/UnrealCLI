# Contributing to UnrealCLI

## Adding a New Bridge Function

Bridge functions are C++ UFUNCTIONs in the UCLIBridge plugin that get exposed to LLM agents through the MCP server.

### 1. Choose the right library file

Each domain has its own header and implementation file under `plugin/UCLIBridge/Source/UCLIBridge/`:

```
Public/<Domain>Library.h
Private/<Domain>Library.cpp
```

If your function fits an existing domain (e.g., `BlueprintLibrary` for Blueprint operations), add it there. Only create a new domain library if the functionality is genuinely distinct from all 24 existing domains.

### 2. Write the UFUNCTION

```cpp
UFUNCTION(BlueprintCallable, Category = "UCLI|YourDomain")
static FUCLIResponse YourFunctionName(const FString& RequiredParam, const FString& OptionalParam = TEXT(""));
```

### 3. Use structured responses

Every bridge function must return `FUCLIResponse`. Use the macros from `UCLIResponse.h`:

```cpp
// Success — return a value (asset path, GUID, confirmation)
return UCLI_OK(CreatedAssetPath);

// Failure — return an error with an actionable hint
return UCLI_FAIL("Could not find skeleton at: " + SkeletonPath)
    .Hint("Use FindAssets with ClassFilter=Skeleton to locate valid skeleton paths");
```

The `hint` field is critical. It tells the LLM what to try next when something fails, preventing cascading errors.

### 4. Compile and regenerate the registry

1. Compile the Unreal project (the UCLIBridge plugin).
2. Launch the editor.
3. Regenerate the registry:

```bash
curl -s -X PUT http://localhost:30010/remote/object/call \
  -H "Content-Type: application/json" \
  -d '{"objectPath":"/Script/UCLIBridge.Default__UCLIRegistryGenerator","functionName":"GenerateRegistry","parameters":{}}'
```

4. Copy the updated `generated-registry.json` to the repo root.
5. Restart the MCP server.

The MCP server discovers new commands automatically from the registry -- no TypeScript changes needed.

## Adding a New Recipe

Recipes are JSON files that chain multiple bridge/engine commands into reusable workflows.

### 1. Create the JSON file

Add a new file to `mcp-server/src/recipes/` following the naming convention: `your-recipe-name.json`.

See `docs/recipe-guide.md` for the full schema and a worked example.

### 2. Key requirements

- `name` must be unique across all recipes (snake_case).
- All bridge commands referenced in steps must be live (not stubbed). Check `CAPABILITY_STATUS.md`.
- Include sensible `default` values for inputs so the recipe works out of the box.
- Use `"optional": true` on non-critical steps (cosmetic additions, secondary tracks).
- Use `"as": "alias"` on steps whose results are referenced later.

### 3. Test it

1. Rebuild: `cd mcp-server && npm run build`
2. Start UE with the UCLIBridge plugin.
3. Start the MCP server: `cd mcp-server && npm run dev`
4. Call: `unreal_recipe(recipeName="your_recipe", inputs={...})`
5. Verify assets appear in the Content Browser.

## Running Tests

```bash
cd mcp-server
npm test
```

Tests cover registry loading, parameter validation, recipe interpolation, and transport error handling. All tests must pass before merging.

## Running Linting and Formatting

```bash
cd mcp-server
npm run lint       # Check for lint errors
npm run format     # Auto-format code
```

## CI Requirements

All pull requests must pass these checks:

1. **Typecheck:** `npm run typecheck` -- TypeScript strict mode, no implicit any.
2. **Lint:** `npm run lint` -- ESLint with the project configuration.
3. **Test:** `npm test` -- All test suites pass.

CI runs these commands inside the `mcp-server/` directory.

## Code Style Conventions

### TypeScript (MCP server)

- **Strict mode:** `strict: true` in `tsconfig.json`. No `any` types unless absolutely necessary.
- **Structured errors:** Never throw raw strings. Use the structured envelope pattern (`{ ok, value, error, hint }`).
- **Hints for self-correction:** When returning errors, include a `hint` that tells the LLM what to do next. This is the single most important pattern in the codebase.
- **Parameter validation:** Validate parameter names against the registry before sending to UE. Unknown parameters should produce clear errors, not silent failures.
- **Write verification:** After property writes, read back the value to confirm it was applied. UE silently ignores writes on some property types.

### C++ (UCLIBridge plugin)

- Every UFUNCTION returns `FUCLIResponse`.
- Use `UCLI_OK(value)` for success, `UCLI_FAIL("message").Hint("suggestion")` for failure.
- Always validate input paths before using them (check asset exists, check path format).
- Strip trailing slashes from package paths.
- Document parameter expectations in the UFUNCTION's `Category` metadata.

## Testing Against Live Unreal Engine

For integration testing:

1. Open a UE project with the UCLIBridge plugin installed.
2. Start the MCP server with debug logging: `UE_DEBUG=1 npm run dev`
3. Use `unreal_discover` to verify your new commands appear in the registry.
4. Test individual commands before writing recipes that depend on them.
5. Check the UE Output Log for any C++ errors that do not surface through the HTTP response.

## Project Structure Reference

```
UnrealCLI/
├── plugin/UCLIBridge/          <- C++ plugin (add new UFUNCTIONs here)
│   └── Source/UCLIBridge/
│       ├── Public/*.h          <- Headers, one per domain
│       └── Private/*.cpp       <- Implementations
├── mcp-server/                 <- MCP server (TypeScript)
│   ├── src/
│   │   ├── index.ts            <- 9 MCP tools, transport layer
│   │   ├── recipe-engine.ts    <- Recipe executor
│   │   └── recipes/*.json      <- Recipe definitions
│   └── tests/                  <- Test suites
├── generated-registry.json     <- Auto-generated, do not edit
└── CAPABILITY_STATUS.md        <- Domain status tracking
```
