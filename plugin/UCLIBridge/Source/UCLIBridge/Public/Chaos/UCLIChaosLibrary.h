#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIChaosLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIChaosLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a GeometryCollection asset using IAssetTools factory. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateGeometryCollection(const FString& PackagePath, const FString& Name);

    /** Set damage threshold on a specific fracture level. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetDamageThreshold(const FString& GeometryCollectionPath, int32 Level, float Threshold);

    /** Set cluster settings on a geometry collection. ClusterMode: None, Distance, etc. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetClusterSettings(const FString& GeometryCollectionPath, const FString& ClusterMode, int32 MaxClusterLevel);

    /** Create a FieldSystem asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateFieldSystem(const FString& PackagePath, const FString& Name);

    /** List fracture levels in a geometry collection. Returns level info as comma-separated string. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListGeometryCollectionLevels(const FString& GeometryCollectionPath);

    /** Set a material on all geometry in a geometry collection. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetGeometryCollectionMaterial(const FString& GeometryCollectionPath, const FString& MaterialPath);
};
