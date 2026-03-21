#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIAssetLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIAssetLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Deletes an asset. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool DeleteAsset(const FString& AssetPath);

    /** Renames/moves an asset to a new path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RenameAsset(const FString& AssetPath, const FString& NewPath);

    /** Duplicates an asset. Returns the new asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString DuplicateAsset(const FString& AssetPath, const FString& NewPackagePath, const FString& NewName);

    /** Searches for assets by name or class. Returns comma-separated asset paths. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString FindAssets(const FString& SearchQuery, const FString& ClassFilter);

    /** Gets the class of an asset. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString GetAssetClass(const FString& AssetPath);

    /** Creates a content browser folder. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool CreateFolder(const FString& FolderPath);

    /** Fixes asset redirectors after moves. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool FixupRedirectors(const FString& FolderPath);

    /** Imports a file from disk into the project. Returns the asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ImportAsset(const FString& FilePath, const FString& DestinationPath);

    /** Exports an asset to disk. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool ExportAsset(const FString& AssetPath, const FString& DestinationFilePath);

    /** Force-saves a specific asset. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SaveAsset(const FString& AssetPath);
};
