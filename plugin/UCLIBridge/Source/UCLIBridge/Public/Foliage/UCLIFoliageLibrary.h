#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIFoliageLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIFoliageLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a UFoliageType_InstancedStaticMesh asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateFoliageType(const FString& PackagePath, const FString& Name, const FString& StaticMeshPath);

    /** Paint foliage instances at a world location. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool PaintFoliageAtLocation(const FString& FoliageTypePath, float X, float Y, float Z, int32 Count);

    /** Remove all foliage instances within a radius of a world location. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveFoliageInRadius(float X, float Y, float Z, float Radius);

    /** Set the density scaling for a foliage type. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetFoliageDensity(const FString& FoliageTypePath, float Density);

    /** List all foliage types used in the current level. Returns comma-separated names. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListFoliageTypes();

    /** Get the number of foliage instances within a radius of a world location. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static int32 GetFoliageCountInRadius(float X, float Y, float Z, float Radius);
};
