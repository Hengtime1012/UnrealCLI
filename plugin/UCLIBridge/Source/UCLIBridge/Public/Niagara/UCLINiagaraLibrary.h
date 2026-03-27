#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLINiagaraLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLINiagaraLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a new Niagara System asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateNiagaraSystem(const FString& PackagePath, const FString& Name);

    /** Add an emitter from a template to a Niagara System. Returns emitter handle name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddEmitter(const FString& SystemPath, const FString& EmitterTemplatePath);

    /** Set a property on a Niagara emitter within a system. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetEmitterProperty(const FString& SystemPath, const FString& EmitterName, const FString& PropertyName, const FString& ValueJson);

    /** Set a system-level property on a Niagara System. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetSystemProperty(const FString& SystemPath, const FString& PropertyName, const FString& ValueJson);

    /** Remove an emitter from a system. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveEmitter(const FString& SystemPath, const FString& EmitterName);

    /** Enable or disable an emitter within a system. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetEmitterEnabled(const FString& SystemPath, const FString& EmitterName, bool bEnabled);

    /** Set the system warmup time in seconds. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetSystemWarmupTime(const FString& SystemPath, float WarmupTime);

    /** Set fixed bounds on the system. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetSystemFixedBounds(const FString& SystemPath, float MinX, float MinY, float MinZ, float MaxX, float MaxY, float MaxZ);

    /** Duplicate an existing emitter within the system. Returns new emitter name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString DuplicateEmitter(const FString& SystemPath, const FString& EmitterName, const FString& NewEmitterName);

    /** List all emitters in a system. Returns comma-separated emitter names. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListEmitters(const FString& SystemPath);

    /** Set CPU vs GPU simulation target on an emitter (CPU or GPU). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetEmitterSimTarget(const FString& SystemPath, const FString& EmitterName, const FString& SimTarget);

    // ---- P3: Enhanced Niagara Queries ----

    /** List all emitters in a system with details. Returns JSON array of {name, enabled} objects. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListNiagaraEmitters(const FString& SystemPath);

    /** Set a property on a Niagara emitter by name. Supports reflection-based and well-known properties. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetNiagaraEmitterProperty(const FString& SystemPath, const FString& EmitterName, const FString& PropertyName, const FString& Value);

    /** Set fixed bounds on a Niagara system for performance optimization. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetNiagaraSystemFixedBounds(const FString& SystemPath, float MinX, float MinY, float MinZ, float MaxX, float MaxY, float MaxZ);
};
