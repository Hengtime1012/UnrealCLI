#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIBridgeLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIBridgeLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString GetVersion();

    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool IsPluginLoaded();

    /** Lists all callable UFUNCTIONs on any UObject. Returns JSON array of {name, params:[{name,type}], returnType}. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListFunctionsOnObject(const FString& ObjectPath);

    /** Describes a UObject — returns class name, all properties with types, and all functions. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString DescribeObject(const FString& ObjectPath);

    /** Audits what needs bridge functions — lists all UFactory subclasses (asset types that need multi-step creation),
     *  all editor subsystems, and their callable function counts. Returns JSON. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AuditEditorCapabilities();

    /** Dumps EVERY BlueprintCallable UFUNCTION across the entire engine, grouped by class.
     *  Returns JSON: { "ClassName": [{ "name": "FuncName", "params": [...], "returnType": "..." }], ... }
     *  This is the "already callable for free" list. Anything NOT here needs a bridge function. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString DumpAllCallableFunctions();

    /** Lists every bridge command across all domains with params and descriptions.
     *  Returns JSON: [{ "domain", "action", "functionName", "library", "params": [{ "name", "type" }] }, ...] */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge|Discovery")
    static FString ListAllCommands();

    /** Checks whether a bridge function exists. If not, searches for similar names and suggests alternatives.
     *  Returns JSON: { "available": bool, "functionName": "...", "suggestion": "Use X instead" } */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge|Discovery")
    static FString CanExecute(const FString& FunctionName);

    /** Begin a named transaction for undo support. Returns transaction description. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge|Transaction")
    static FString BeginTransaction(const FString& Description);

    /** End the current transaction. If bCancel is true, all changes since BeginTransaction are undone. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge|Transaction")
    static bool EndTransaction(bool bCancel = false);

    /** Toggle GIsRunningUnattendedScript to suppress/allow editor dialogs. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge|Health")
    static bool SuppressDialogs(bool bSuppress);

    /** Clear dirty flags, stop PIE, and request a clean editor shutdown (no save prompts). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge|Health")
    static bool RequestEditorClose();
};
