#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIPCGLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIPCGLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a new PCG Graph asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreatePCGGraph(const FString& PackagePath, const FString& Name);

    /** Spawn a PCG Volume actor in the specified world. Returns actor path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreatePCGVolume(const FString& WorldName);

    /** List all nodes in a PCG graph. Returns comma-separated node names. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListPCGNodes(const FString& PCGGraphPath);

    /** Execute (generate) the PCG component on the specified actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool ExecutePCGComponent(const FString& ActorPath);

    /** Set a PCG graph asset on a PCG volume actor's component. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPCGGraphOnVolume(const FString& ActorPath, const FString& PCGGraphPath);

    /** Clean up generated content from a PCG component on the specified actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool CleanupPCGComponent(const FString& ActorPath);

    /** Set the volume bounds size on a PCG volume actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPCGVolumeSize(const FString& ActorPath, float SizeX, float SizeY, float SizeZ);
};
