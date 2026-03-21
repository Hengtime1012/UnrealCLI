#include "Landscape/UCLILandscapeLibrary.h"

#include "LandscapeProxy.h"
#include "LandscapeInfo.h"
#include "LandscapeEditorObject.h"
#include "LandscapeGrassType.h"
#include "Landscape.h"
#include "LandscapeSplineActor.h"
#include "LandscapeFileFormatInterface.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "Editor.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "Misc/FileHelper.h"
#include "UCLIResponse.h"

FString UUCLILandscapeLibrary::CreateLandscape(const FString& WorldName, int32 NumSectionsX, int32 NumSectionsY, int32 QuadsPerSection, int32 ComponentSizeQuads)
{
    // TODO: The ALandscapeProxy::Import() signature changed significantly in UE 5.7.
    // This function needs to be updated to match the new API.
    return UCLI_FAIL("CreateLandscape is not yet supported in UE 5.7 due to API changes")
        .Hint("Use the Landscape editor mode instead");
}

bool UUCLILandscapeLibrary::ImportHeightmap(const FString& LandscapePath, const FString& HeightmapFilePath)
{
    // TODO: SetHeightData is on FLandscapeEditDataInterface in UE 5.7, not on ULandscapeInfo directly.
    // This function needs to be updated to use the new edit data interface API.
    return UCLI_BOOL_FAIL("ImportHeightmap is not yet supported in UE 5.7 due to API changes")
        .Hint("Use the Landscape editor mode instead");
}

bool UUCLILandscapeLibrary::ImportWeightmap(const FString& LandscapePath, const FString& LayerName, const FString& WeightmapFilePath)
{
    // TODO: SetAlphaData is on FLandscapeEditDataInterface in UE 5.7, not on ULandscapeInfo directly.
    // This function needs to be updated to use the new edit data interface API.
    return UCLI_BOOL_FAIL("ImportWeightmap is not yet supported in UE 5.7 due to API changes")
        .Hint("Use the Landscape editor mode instead");
}

bool UUCLILandscapeLibrary::SetLayerInfo(const FString& LandscapePath, const FString& LayerName, const FString& MaterialPath)
{
    ALandscapeProxy* Landscape = nullptr;
    for (TObjectIterator<ALandscapeProxy> It; It; ++It)
    {
        if (It->GetPathName() == LandscapePath || It->GetName() == LandscapePath)
        {
            Landscape = *It;
            break;
        }
    }

    if (!Landscape)
    {
        Landscape = LoadObject<ALandscapeProxy>(nullptr, *LandscapePath);
    }

    if (!Landscape)
    {
        return UCLI_BOOL_FAIL("Could not find landscape %s", *LandscapePath)
            .Hint("Use FindAssets with ClassFilter=LandscapeLayerInfoObject to find landscape assets");
    }

    UMaterialInterface* Material = LoadObject<UMaterialInterface>(nullptr, *MaterialPath);
    if (!Material)
    {
        return UCLI_BOOL_FAIL("Could not load material %s", *MaterialPath)
            .Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    ULandscapeInfo* LandscapeInfo = Landscape->GetLandscapeInfo();
    if (!LandscapeInfo)
    {
        return UCLI_BOOL_FAIL("Could not get LandscapeInfo for %s", *LandscapePath)
            .Hint("The landscape may not be fully initialized — ensure it is placed in a level");
    }

    // Find or create layer info
    for (FLandscapeInfoLayerSettings& LayerSettings : LandscapeInfo->Layers)
    {
        if (LayerSettings.LayerName == FName(*LayerName))
        {
            if (LayerSettings.LayerInfoObj)
            {
                LayerSettings.LayerInfoObj->PhysMaterial = nullptr;
                LayerSettings.LayerInfoObj->MarkPackageDirty();
            }
            Landscape->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Layer %s not found on landscape %s", *LayerName, *LandscapePath)
        .Hint("Use FindAssets with ClassFilter=LandscapeLayerInfoObject to find valid layer names");
}

float UUCLILandscapeLibrary::GetHeightAtLocation(float WorldX, float WorldY)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: No editor world available"));
        return 0.0f;
    }

    for (TActorIterator<ALandscapeProxy> It(World); It; ++It)
    {
        ALandscapeProxy* Landscape = *It;
        if (!Landscape) continue;

        FVector Location(WorldX, WorldY, 0.0f);
        TOptional<float> Height = Landscape->GetHeightAtLocation(Location);
        if (Height.IsSet())
        {
            return Height.GetValue();
        }
    }

    UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: No landscape found at location (%f, %f)"), WorldX, WorldY);
    return 0.0f;
}

FString UUCLILandscapeLibrary::AddLandscapeSpline(const FString& LandscapePath)
{
    ALandscapeProxy* Landscape = nullptr;
    for (TObjectIterator<ALandscapeProxy> It; It; ++It)
    {
        if (It->GetPathName() == LandscapePath || It->GetName() == LandscapePath)
        {
            Landscape = *It;
            break;
        }
    }

    if (!Landscape)
    {
        Landscape = LoadObject<ALandscapeProxy>(nullptr, *LandscapePath);
    }

    if (!Landscape)
    {
        return UCLI_FAIL("Could not find landscape %s", *LandscapePath)
            .Hint("Use FindAssets with ClassFilter=LandscapeLayerInfoObject to find landscape assets");
    }

    UWorld* World = Landscape->GetWorld();
    if (!World)
    {
        return UCLI_FAIL("Landscape %s has no world", *LandscapePath)
            .Hint("Ensure the landscape is placed in a level that is currently open");
    }

    FActorSpawnParameters SpawnParams;
    SpawnParams.OverrideLevel = Landscape->GetLevel();

    ALandscapeSplineActor* SplineActor = World->SpawnActor<ALandscapeSplineActor>(Landscape->GetActorLocation(), FRotator::ZeroRotator, SpawnParams);
    if (!SplineActor)
    {
        return UCLI_FAIL("Failed to spawn landscape spline actor")
            .Hint("The level may be locked or read-only");
    }

    SplineActor->MarkPackageDirty();

    return UCLI_OK(SplineActor->GetPathName());
}

FString UUCLILandscapeLibrary::CreateLandscapeGrassType(const FString& PackagePath, const FString& Name)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    ULandscapeGrassType* GrassType = NewObject<ULandscapeGrassType>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!GrassType)
    {
        return UCLI_FAIL("Failed to create LandscapeGrassType %s", *Name)
            .Hint("Try a different name — the name may conflict with an existing asset");
    }

    FAssetRegistryModule::AssetCreated(GrassType);
    GrassType->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, GrassType, *PackageFileName, SaveArgs);

    return UCLI_OK(GrassType->GetPathName());
}

bool UUCLILandscapeLibrary::SetLandscapeMaterial(const FString& LandscapePath, const FString& MaterialPath)
{
    ALandscapeProxy* Landscape = nullptr;
    for (TObjectIterator<ALandscapeProxy> It; It; ++It)
    {
        if (It->GetPathName() == LandscapePath || It->GetName() == LandscapePath)
        {
            Landscape = *It;
            break;
        }
    }

    if (!Landscape)
    {
        Landscape = LoadObject<ALandscapeProxy>(nullptr, *LandscapePath);
    }

    if (!Landscape)
    {
        return UCLI_BOOL_FAIL("Could not find landscape %s", *LandscapePath)
            .Hint("Use FindAssets with ClassFilter=LandscapeLayerInfoObject to find landscape assets");
    }

    UMaterialInterface* Material = LoadObject<UMaterialInterface>(nullptr, *MaterialPath);
    if (!Material)
    {
        return UCLI_BOOL_FAIL("Could not load material %s", *MaterialPath)
            .Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    Landscape->LandscapeMaterial = Material;
    Landscape->MarkPackageDirty();

    return UCLI_BOOL_OK();
}
