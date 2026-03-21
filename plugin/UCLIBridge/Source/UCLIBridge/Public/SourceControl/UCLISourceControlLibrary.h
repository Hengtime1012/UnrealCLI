#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLISourceControlLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLISourceControlLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** Checks out files from source control. FilePaths is comma-separated. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool CheckOutFiles(const FString& FilePaths);

	/** Reverts files in source control. FilePaths is comma-separated. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool RevertFiles(const FString& FilePaths);

	/** Gets source control status for a file. Returns JSON with status info. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static FString GetFileStatus(const FString& FilePath);

	/** Marks new files for add in source control. FilePaths is comma-separated. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool MarkForAdd(const FString& FilePaths);
};
