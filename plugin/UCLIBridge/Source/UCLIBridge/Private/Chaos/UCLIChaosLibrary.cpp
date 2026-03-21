#include "Chaos/UCLIChaosLibrary.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UCLIResponse.h"

FString UUCLIChaosLibrary::CreateGeometryCollection(const FString& PackagePath, const FString& Name)
{
    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();
    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* Factory = nullptr;
    for (UFactory* F : Factories)
    {
        if (F && F->GetSupportedClass() && F->GetSupportedClass()->GetName().Contains(TEXT("GeometryCollection")))
        { Factory = F; break; }
    }
    if (!Factory)
    {
        return UCLI_FAIL("No GeometryCollection factory found — is the Chaos plugin enabled?")
            .Hint("Ensure the GeometryCollectionEditor plugin is enabled in the project");
    }
    UObject* Asset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), nullptr, Factory);
    if (!Asset)
    {
        return UCLI_FAIL("Failed to create GeometryCollection asset: %s/%s", *PackagePath, *Name)
            .Hint("Ensure PackagePath starts with /Game/ and Name contains no special characters");
    }
    return UCLI_OK(Asset->GetPathName());
}

bool UUCLIChaosLibrary::SetDamageThreshold(const FString& GCPath, int32 Level, float Threshold)
{
    return UCLI_BOOL_FAIL("SetDamageThreshold is not yet implemented")
        .Hint("Use FindAssets with ClassFilter=GeometryCollection to verify the asset exists");
}

bool UUCLIChaosLibrary::SetClusterSettings(const FString& GCPath, const FString& ClusterMode, int32 MaxLevel)
{
    return UCLI_BOOL_FAIL("SetClusterSettings is not yet implemented")
        .Hint("Use FindAssets with ClassFilter=GeometryCollection to verify the asset exists");
}

FString UUCLIChaosLibrary::CreateFieldSystem(const FString& PackagePath, const FString& Name)
{
    return UCLI_FAIL("CreateFieldSystem is not yet implemented")
        .Hint("Use FindAssets with ClassFilter=GeometryCollection to find existing destruction assets");
}

FString UUCLIChaosLibrary::ListGeometryCollectionLevels(const FString& GCPath)
{
    return UCLI_FAIL("ListGeometryCollectionLevels is not yet implemented")
        .Hint("Use FindAssets with ClassFilter=GeometryCollection to verify the asset exists");
}

bool UUCLIChaosLibrary::SetGeometryCollectionMaterial(const FString& GCPath, const FString& MaterialPath)
{
    return UCLI_BOOL_FAIL("SetGeometryCollectionMaterial is not yet implemented")
        .Hint("Use FindAssets with ClassFilter=GeometryCollection to verify the asset exists, and FindAssets with ClassFilter=Material for valid materials");
}
