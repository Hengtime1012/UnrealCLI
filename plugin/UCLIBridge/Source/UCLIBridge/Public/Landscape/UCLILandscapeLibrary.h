#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLILandscapeLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLILandscapeLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a Landscape in the specified world. Returns landscape path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateLandscape(const FString& WorldName, int32 NumSectionsX, int32 NumSectionsY, int32 QuadsPerSection, int32 ComponentSizeQuads);

    /** Import a heightmap from a PNG/RAW file into a landscape. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool ImportHeightmap(const FString& LandscapePath, const FString& HeightmapFilePath);

    /** Import a weightmap for a specific layer from a file. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool ImportWeightmap(const FString& LandscapePath, const FString& LayerName, const FString& WeightmapFilePath);

    /** Set material for a landscape paint layer. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetLayerInfo(const FString& LandscapePath, const FString& LayerName, const FString& MaterialPath);

    /** Query landscape height at a world position. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static float GetHeightAtLocation(float WorldX, float WorldY);

    /** Create a landscape spline actor. Returns spline actor path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddLandscapeSpline(const FString& LandscapePath);

    /** Create a LandscapeGrassType asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateLandscapeGrassType(const FString& PackagePath, const FString& Name);

    /** Set the landscape's material. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetLandscapeMaterial(const FString& LandscapePath, const FString& MaterialPath);
};
