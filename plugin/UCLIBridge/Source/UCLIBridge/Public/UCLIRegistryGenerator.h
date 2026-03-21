#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIRegistryGenerator.generated.h"

/**
 * Generates the TypeScript registry.ts by iterating UE reflection data
 * on all UCLIBridge library classes. Call via Remote Control:
 *   /Script/UCLIBridge.Default__UCLIRegistryGenerator :: GenerateRegistry
 * Returns the full registry as a JSON string.
 */
UCLASS()
class UCLIBRIDGE_API UUCLIRegistryGenerator : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Generates a JSON registry of all UCLIBridge UFUNCTIONs from reflection data. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString GenerateRegistry();
};
