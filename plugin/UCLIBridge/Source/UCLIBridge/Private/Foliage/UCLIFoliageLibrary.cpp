#include "Foliage/UCLIFoliageLibrary.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "UCLIResponse.h"

FString UUCLIFoliageLibrary::CreateFoliageType(const FString& PackagePath, const FString& Name, const FString& StaticMeshPath)
{
    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();
    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* Factory = nullptr;
    for (UFactory* F : Factories)
    {
        if (F && F->GetSupportedClass() && F->GetSupportedClass()->GetName().Contains(TEXT("FoliageType")))
        { Factory = F; break; }
    }
    if (!Factory)
    {
        return UCLI_FAIL("No FoliageType factory found")
            .Hint("Ensure the Foliage plugin is enabled in the project");
    }
    UObject* Asset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), nullptr, Factory);
    if (!Asset)
    {
        return UCLI_FAIL("Failed to create FoliageType %s at %s", *Name, *PackagePath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }
    return UCLI_OK(Asset->GetPathName());
}

bool UUCLIFoliageLibrary::PaintFoliageAtLocation(const FString& FoliageTypePath, float X, float Y, float Z, int32 Count)
{
    return UCLI_BOOL_FAIL("PaintFoliageAtLocation is not yet implemented")
        .Hint("Use FindAssets with ClassFilter=FoliageType to verify the foliage type exists");
}

bool UUCLIFoliageLibrary::RemoveFoliageInRadius(float X, float Y, float Z, float Radius)
{
    return UCLI_BOOL_FAIL("RemoveFoliageInRadius is not yet implemented")
        .Hint("This function is stubbed — use the Foliage editor mode instead");
}

bool UUCLIFoliageLibrary::SetFoliageDensity(const FString& FoliageTypePath, float Density)
{
    return UCLI_BOOL_FAIL("SetFoliageDensity is not yet implemented")
        .Hint("Use FindAssets with ClassFilter=FoliageType to verify the foliage type exists");
}

FString UUCLIFoliageLibrary::ListFoliageTypes()
{
    return UCLI_FAIL("ListFoliageTypes is not yet implemented")
        .Hint("Use FindAssets with ClassFilter=FoliageType to find foliage types in the project");
}

int32 UUCLIFoliageLibrary::GetFoliageCountInRadius(float X, float Y, float Z, float Radius)
{
    UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: GetFoliageCountInRadius stubbed"));
    return 0;
}
