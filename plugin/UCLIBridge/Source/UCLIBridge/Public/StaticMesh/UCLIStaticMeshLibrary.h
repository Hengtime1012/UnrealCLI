#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIStaticMeshLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIStaticMeshLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** Enables or disables Nanite on a static mesh. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetNaniteEnabled(const FString& StaticMeshPath, bool bEnabled);

	/** Sets collision complexity mode. Values: Default, SimpleAndComplex, UseSimpleAsComplex, UseComplexAsSimple. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetCollisionComplexity(const FString& StaticMeshPath, const FString& Complexity);

	/** Generates simple collision. ShapeType: Box, Sphere, Capsule, KDOP10, KDOP18, KDOP26. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool GenerateSimpleCollision(const FString& StaticMeshPath, const FString& ShapeType);

	/** Sets the screen size threshold for a specific LOD level. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetLODScreenSize(const FString& StaticMeshPath, int32 LODIndex, float ScreenSize);

	/** Gets the number of LOD levels on a static mesh. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static int32 GetLODCount(const FString& StaticMeshPath);

	/** Sets the material on a specific slot of a static mesh. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetStaticMeshMaterial(const FString& StaticMeshPath, int32 MaterialSlotIndex, const FString& MaterialPath);
};
