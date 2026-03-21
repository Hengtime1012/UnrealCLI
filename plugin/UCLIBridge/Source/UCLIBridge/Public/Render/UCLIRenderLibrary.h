#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIRenderLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIRenderLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** Creates a Movie Render Pipeline config asset. Returns the asset path. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static FString CreateMovieRenderConfig(const FString& PackagePath, const FString& Name);

	/** Sets the output resolution on a Movie Render config. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetRenderResolution(const FString& ConfigPath, int32 Width, int32 Height);

	/** Sets the output format on a Movie Render config. Format: PNG, EXR, JPEG. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetRenderOutputFormat(const FString& ConfigPath, const FString& Format);

	/** Sets anti-aliasing settings on a Movie Render config. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetRenderAntiAliasing(const FString& ConfigPath, int32 SpatialSamples, int32 TemporalSamples);

	/** Lists all Movie Render Pipeline config assets in the project. Returns comma-separated paths. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static FString ListRenderConfigs();
};
