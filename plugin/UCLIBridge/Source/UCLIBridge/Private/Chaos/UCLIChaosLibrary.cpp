#include "Chaos/UCLIChaosLibrary.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "Materials/MaterialInterface.h"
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
    UObject* Asset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), Factory->GetSupportedClass(), Factory);
    if (!Asset)
    {
        return UCLI_FAIL("Failed to create GeometryCollection asset: %s/%s", *PackagePath, *Name)
            .Hint("Ensure PackagePath starts with /Game/ and Name contains no special characters");
    }
    return UCLI_OK(Asset->GetPathName());
}

bool UUCLIChaosLibrary::SetDamageThreshold(const FString& GCPath, int32 Level, float Threshold)
{
    if (Level < 0)
    {
        return UCLI_BOOL_FAIL("Level must be >= 0, got %d", Level)
            .Hint("Level is the fracture depth index (0 = root cluster)");
    }

    UObject* Asset = LoadObject<UObject>(nullptr, *UCLISanitizePath(GCPath));
    if (!Asset)
    {
        return UCLI_BOOL_FAIL("Could not load GeometryCollection at: %s", *GCPath)
            .Hint("Use FindAssets with ClassFilter=GeometryCollection to find valid paths");
    }

    FArrayProperty* ArrayProp = CastField<FArrayProperty>(Asset->GetClass()->FindPropertyByName(TEXT("DamageThreshold")));
    if (!ArrayProp)
    {
        return UCLI_BOOL_FAIL("Property 'DamageThreshold' not found on %s (class: %s)", *GCPath, *Asset->GetClass()->GetName())
            .Hint("Use unreal_discover with objectPath and describeProperties=true to inspect available properties, or use unreal_write_property as a manual fallback");
    }

    FScriptArrayHelper ArrayHelper(ArrayProp, ArrayProp->ContainerPtrToValuePtr<void>(Asset));

    // Grow the array if needed
    while (ArrayHelper.Num() <= Level)
    {
        ArrayHelper.AddValue();
    }

    FFloatProperty* InnerProp = CastField<FFloatProperty>(ArrayProp->Inner);
    if (!InnerProp)
    {
        return UCLI_BOOL_FAIL("DamageThreshold inner type is not float — unexpected UE version difference")
            .Hint("Use unreal_write_property to set DamageThreshold manually");
    }

    InnerProp->SetFloatingPointPropertyValue(ArrayHelper.GetRawPtr(Level), Threshold);
    Asset->MarkPackageDirty();

    return UCLI_BOOL_OK();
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
    UObject* Asset = LoadObject<UObject>(nullptr, *UCLISanitizePath(GCPath));
    if (!Asset)
    {
        return UCLI_FAIL("Could not load GeometryCollection at: %s", *GCPath)
            .Hint("Use FindAssets with ClassFilter=GeometryCollection to find valid paths");
    }

    // Read DamageThreshold array via reflection
    FArrayProperty* ArrayProp = CastField<FArrayProperty>(Asset->GetClass()->FindPropertyByName(TEXT("DamageThreshold")));
    TArray<float> Thresholds;
    int32 Levels = 0;

    if (ArrayProp)
    {
        FScriptArrayHelper ArrayHelper(ArrayProp, ArrayProp->ContainerPtrToValuePtr<void>(Asset));
        Levels = ArrayHelper.Num();

        FFloatProperty* InnerProp = CastField<FFloatProperty>(ArrayProp->Inner);
        if (InnerProp)
        {
            for (int32 i = 0; i < Levels; ++i)
            {
                Thresholds.Add(InnerProp->GetFloatingPointPropertyValue(ArrayHelper.GetRawPtr(i)));
            }
        }
    }

    // Build JSON response
    TSharedRef<FJsonObject> Json = MakeShared<FJsonObject>();
    Json->SetNumberField(TEXT("levels"), Levels);

    TArray<TSharedPtr<FJsonValue>> ThresholdArray;
    for (float T : Thresholds)
    {
        ThresholdArray.Add(MakeShared<FJsonValueNumber>(T));
    }
    Json->SetArrayField(TEXT("damageThresholds"), ThresholdArray);

    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);
    FJsonSerializer::Serialize(Json, Writer);

    return UCLI_OK(Output);
}

bool UUCLIChaosLibrary::SetGeometryCollectionMaterial(const FString& GCPath, const FString& MaterialPath)
{
    UObject* Asset = LoadObject<UObject>(nullptr, *UCLISanitizePath(GCPath));
    if (!Asset)
    {
        return UCLI_BOOL_FAIL("Could not load GeometryCollection at: %s", *GCPath)
            .Hint("Use FindAssets with ClassFilter=GeometryCollection to find valid paths");
    }

    UMaterialInterface* Mat = LoadObject<UMaterialInterface>(nullptr, *UCLISanitizePath(MaterialPath));
    if (!Mat)
    {
        return UCLI_BOOL_FAIL("Could not load material at: %s", *MaterialPath)
            .Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    FArrayProperty* ArrayProp = CastField<FArrayProperty>(Asset->GetClass()->FindPropertyByName(TEXT("Materials")));
    if (!ArrayProp)
    {
        return UCLI_BOOL_FAIL("Property 'Materials' not found on %s (class: %s)", *GCPath, *Asset->GetClass()->GetName())
            .Hint("Use unreal_discover with objectPath and describeProperties=true to inspect available properties, or use unreal_write_property as a manual fallback");
    }

    FScriptArrayHelper ArrayHelper(ArrayProp, ArrayProp->ContainerPtrToValuePtr<void>(Asset));
    FObjectProperty* InnerProp = CastField<FObjectProperty>(ArrayProp->Inner);
    if (!InnerProp)
    {
        return UCLI_BOOL_FAIL("Materials inner type is not UObject* — unexpected type")
            .Hint("Use unreal_write_property to set Materials manually");
    }

    if (ArrayHelper.Num() == 0)
    {
        // Add a new slot and assign the material
        ArrayHelper.AddValue();
        InnerProp->SetObjectPropertyValue(ArrayHelper.GetRawPtr(0), Mat);
    }
    else
    {
        // Overwrite all existing material slots with the new material
        for (int32 i = 0; i < ArrayHelper.Num(); ++i)
        {
            InnerProp->SetObjectPropertyValue(ArrayHelper.GetRawPtr(i), Mat);
        }
    }

    Asset->MarkPackageDirty();

    return UCLI_BOOL_OK();
}
