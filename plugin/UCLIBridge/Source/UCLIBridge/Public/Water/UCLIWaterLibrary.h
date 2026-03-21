#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIWaterLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIWaterLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Spawn a WaterBodyLake actor at the given location. Returns actor path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateWaterBodyLake(float X, float Y, float Z);

    /** Spawn a WaterBodyRiver actor at the given location. Returns actor path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateWaterBodyRiver(float X, float Y, float Z);

    /** Spawn a WaterBodyOcean actor at the given location. Returns actor path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateWaterBodyOcean(float X, float Y, float Z);

    /** Set the water material on a water body actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWaterMaterial(const FString& ActorPath, const FString& MaterialPath);

    /** Set wave settings on a water body actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWaveSettings(const FString& ActorPath, float WaveAmplitude, float WaveLength, float WaveSpeed);
};
