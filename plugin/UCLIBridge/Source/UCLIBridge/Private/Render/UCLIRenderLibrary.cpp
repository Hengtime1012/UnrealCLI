#include "Render/UCLIRenderLibrary.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "UObject/UnrealType.h"
#include "UCLIResponse.h"

/** Helper: search an object and its sub-objects for a property by candidate names, set int32 value. */
static bool SetIntPropertyOnObject(UObject* Obj, const TArray<FString>& NameCandidates, int32 Value)
{
    for (TFieldIterator<FProperty> PropIt(Obj->GetClass()); PropIt; ++PropIt)
    {
        FProperty* Prop = *PropIt;
        for (const FString& Candidate : NameCandidates)
        {
            if (Prop->GetName().Contains(Candidate))
            {
                if (FIntProperty* IntProp = CastField<FIntProperty>(Prop))
                {
                    IntProp->SetPropertyValue_InContainer(Obj, Value);
                    return true;
                }
                else if (FUInt32Property* UIntProp = CastField<FUInt32Property>(Prop))
                {
                    UIntProp->SetPropertyValue_InContainer(Obj, (uint32)Value);
                    return true;
                }
            }
        }
    }
    return false;
}

/** Helper: search an object for a string property by candidate names, set value. */
static bool SetStringPropertyOnObject(UObject* Obj, const TArray<FString>& NameCandidates, const FString& Value)
{
    for (TFieldIterator<FProperty> PropIt(Obj->GetClass()); PropIt; ++PropIt)
    {
        FProperty* Prop = *PropIt;
        for (const FString& Candidate : NameCandidates)
        {
            if (Prop->GetName().Contains(Candidate))
            {
                if (FStrProperty* StrProp = CastField<FStrProperty>(Prop))
                {
                    StrProp->SetPropertyValue_InContainer(Obj, Value);
                    return true;
                }
                else if (FNameProperty* NameProp = CastField<FNameProperty>(Prop))
                {
                    NameProp->SetPropertyValue_InContainer(Obj, FName(*Value));
                    return true;
                }
            }
        }
    }
    return false;
}

/** Helper: search an object for an enum property by candidate names, set value by string. */
static bool SetEnumPropertyOnObject(UObject* Obj, const TArray<FString>& NameCandidates, const FString& Value)
{
    for (TFieldIterator<FProperty> PropIt(Obj->GetClass()); PropIt; ++PropIt)
    {
        FProperty* Prop = *PropIt;
        for (const FString& Candidate : NameCandidates)
        {
            if (Prop->GetName().Contains(Candidate))
            {
                if (FEnumProperty* EnumProp = CastField<FEnumProperty>(Prop))
                {
                    UEnum* Enum = EnumProp->GetEnum();
                    if (Enum)
                    {
                        int64 EnumVal = Enum->GetValueByNameString(Value);
                        if (EnumVal == INDEX_NONE)
                        {
                            // Try partial match
                            for (int32 i = 0; i < Enum->NumEnums(); i++)
                            {
                                if (Enum->GetNameStringByIndex(i).Contains(Value))
                                {
                                    EnumVal = Enum->GetValueByIndex(i);
                                    break;
                                }
                            }
                        }
                        if (EnumVal != INDEX_NONE)
                        {
                            FNumericProperty* UnderlyingProp = EnumProp->GetUnderlyingProperty();
                            void* PropAddr = EnumProp->ContainerPtrToValuePtr<void>(Obj);
                            UnderlyingProp->SetIntPropertyValue(PropAddr, EnumVal);
                            return true;
                        }
                    }
                }
                else if (FByteProperty* ByteProp = CastField<FByteProperty>(Prop))
                {
                    if (ByteProp->Enum)
                    {
                        int64 EnumVal = ByteProp->Enum->GetValueByNameString(Value);
                        if (EnumVal == INDEX_NONE)
                        {
                            for (int32 i = 0; i < ByteProp->Enum->NumEnums(); i++)
                            {
                                if (ByteProp->Enum->GetNameStringByIndex(i).Contains(Value))
                                {
                                    EnumVal = ByteProp->Enum->GetValueByIndex(i);
                                    break;
                                }
                            }
                        }
                        if (EnumVal != INDEX_NONE)
                        {
                            ByteProp->SetPropertyValue_InContainer(Obj, (uint8)EnumVal);
                            return true;
                        }
                    }
                }
            }
        }
    }
    return false;
}

/** Helper: collect all sub-objects from an array property on a config (e.g., GetAllSettings). */
static TArray<UObject*> GetConfigSettings(UObject* Config)
{
    TArray<UObject*> Settings;

    // Look for array properties containing UObject pointers (settings arrays)
    for (TFieldIterator<FProperty> PropIt(Config->GetClass()); PropIt; ++PropIt)
    {
        FProperty* Prop = *PropIt;
        if (FArrayProperty* ArrayProp = CastField<FArrayProperty>(Prop))
        {
            if (FObjectProperty* InnerObjProp = CastField<FObjectProperty>(ArrayProp->Inner))
            {
                FScriptArrayHelper ArrayHelper(ArrayProp, ArrayProp->ContainerPtrToValuePtr<void>(Config));
                for (int32 i = 0; i < ArrayHelper.Num(); i++)
                {
                    UObject* Element = InnerObjProp->GetObjectPropertyValue(ArrayHelper.GetRawPtr(i));
                    if (Element)
                    {
                        Settings.Add(Element);
                    }
                }
            }
        }
    }
    return Settings;
}

FString UUCLIRenderLibrary::CreateMovieRenderConfig(const FString& PackagePath, const FString& Name)
{
    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();
    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* Factory = nullptr;
    for (UFactory* F : Factories)
    {
        if (F && F->GetSupportedClass() && F->GetSupportedClass()->GetName().Contains(TEXT("MoviePipeline")))
        { Factory = F; break; }
    }
    if (!Factory)
    {
        return UCLI_FAIL("No MovieRenderPipeline factory found — is the Movie Render Queue plugin enabled?")
            .Hint("Ensure the MovieRenderPipelineCore plugin is enabled in the project");
    }
    UObject* Asset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), nullptr, Factory);
    if (!Asset)
    {
        return UCLI_FAIL("Failed to create MovieRenderConfig asset: %s/%s", *PackagePath, *Name)
            .Hint("Ensure PackagePath starts with /Game/ and Name contains no special characters");
    }
    return UCLI_OK(Asset->GetPathName());
}

bool UUCLIRenderLibrary::SetRenderResolution(const FString& ConfigPath, int32 Width, int32 Height)
{
    UObject* Config = LoadObject<UObject>(nullptr, *UCLISanitizePath(ConfigPath));
    if (!Config)
    {
        return UCLI_BOOL_FAIL("Could not load render config: %s", *ConfigPath)
            .Hint("Use FindAssets with ClassFilter=MoviePipelinePrimaryConfig to find valid config paths.");
    }

    TArray<FString> WidthNames = { TEXT("OutputResolutionX"), TEXT("CustomWidth"), TEXT("ResolutionX"), TEXT("Width") };
    TArray<FString> HeightNames = { TEXT("OutputResolutionY"), TEXT("CustomHeight"), TEXT("ResolutionY"), TEXT("Height") };

    bool bWidthSet = SetIntPropertyOnObject(Config, WidthNames, Width);
    bool bHeightSet = SetIntPropertyOnObject(Config, HeightNames, Height);

    // If not found directly on config, search settings sub-objects
    if (!bWidthSet || !bHeightSet)
    {
        TArray<UObject*> Settings = GetConfigSettings(Config);
        for (UObject* Setting : Settings)
        {
            if (!bWidthSet) bWidthSet = SetIntPropertyOnObject(Setting, WidthNames, Width);
            if (!bHeightSet) bHeightSet = SetIntPropertyOnObject(Setting, HeightNames, Height);
            if (bWidthSet && bHeightSet) break;
        }
    }

    // Also try setting an FIntPoint property named "OutputResolution" or "Resolution"
    if (!bWidthSet || !bHeightSet)
    {
        auto TrySetResolutionPoint = [&](UObject* Obj) -> bool
        {
            for (TFieldIterator<FProperty> PropIt(Obj->GetClass()); PropIt; ++PropIt)
            {
                FProperty* Prop = *PropIt;
                if (Prop->GetName().Contains(TEXT("Resolution")) || Prop->GetName().Contains(TEXT("OutputSize")))
                {
                    if (FStructProperty* StructProp = CastField<FStructProperty>(Prop))
                    {
                        if (StructProp->Struct && StructProp->Struct->GetName() == TEXT("IntPoint"))
                        {
                            FIntPoint* PointPtr = StructProp->ContainerPtrToValuePtr<FIntPoint>(Obj);
                            if (PointPtr)
                            {
                                PointPtr->X = Width;
                                PointPtr->Y = Height;
                                return true;
                            }
                        }
                    }
                }
            }
            return false;
        };

        if (TrySetResolutionPoint(Config))
        {
            bWidthSet = bHeightSet = true;
        }
        else
        {
            TArray<UObject*> Settings = GetConfigSettings(Config);
            for (UObject* Setting : Settings)
            {
                if (TrySetResolutionPoint(Setting))
                {
                    bWidthSet = bHeightSet = true;
                    break;
                }
            }
        }
    }

    if (bWidthSet || bHeightSet)
    {
        Config->MarkPackageDirty();
        if (!bWidthSet || !bHeightSet)
        {
            UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: SetRenderResolution only partially succeeded (width=%s, height=%s) on %s"),
                bWidthSet ? TEXT("set") : TEXT("not found"),
                bHeightSet ? TEXT("set") : TEXT("not found"),
                *ConfigPath);
        }
        return UCLI_BOOL_OK();
    }

    return UCLI_BOOL_FAIL("Could not find resolution properties on config: %s (class: %s)", *ConfigPath, *Config->GetClass()->GetName())
        .Hint("Use unreal_discover with describeProperties=true on the config to inspect available properties. Then use unreal_write_property as a fallback.");
}

bool UUCLIRenderLibrary::SetRenderOutputFormat(const FString& ConfigPath, const FString& Format)
{
    UObject* Config = LoadObject<UObject>(nullptr, *UCLISanitizePath(ConfigPath));
    if (!Config)
    {
        return UCLI_BOOL_FAIL("Could not load render config: %s", *ConfigPath)
            .Hint("Use FindAssets with ClassFilter=MoviePipelinePrimaryConfig to find valid config paths.");
    }

    TArray<FString> FormatNames = { TEXT("OutputFormat"), TEXT("FileNameFormat"), TEXT("FileType"), TEXT("ImageFormat") };

    // Try enum first, then string
    bool bSet = SetEnumPropertyOnObject(Config, FormatNames, Format);
    if (!bSet)
    {
        bSet = SetStringPropertyOnObject(Config, FormatNames, Format);
    }

    // Search settings sub-objects
    if (!bSet)
    {
        TArray<UObject*> Settings = GetConfigSettings(Config);
        for (UObject* Setting : Settings)
        {
            bSet = SetEnumPropertyOnObject(Setting, FormatNames, Format);
            if (!bSet) bSet = SetStringPropertyOnObject(Setting, FormatNames, Format);
            if (bSet) break;
        }
    }

    if (bSet)
    {
        Config->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    return UCLI_BOOL_FAIL("Could not find output format property on config: %s (class: %s)", *ConfigPath, *Config->GetClass()->GetName())
        .Hint("Valid formats: PNG, EXR, JPEG, BMP. Use unreal_discover with describeProperties=true on the config to inspect properties. Use unreal_write_property as a fallback.");
}

bool UUCLIRenderLibrary::SetRenderAntiAliasing(const FString& ConfigPath, int32 Spatial, int32 Temporal)
{
    UObject* Config = LoadObject<UObject>(nullptr, *UCLISanitizePath(ConfigPath));
    if (!Config)
    {
        return UCLI_BOOL_FAIL("Could not load render config: %s", *ConfigPath)
            .Hint("Use FindAssets with ClassFilter=MoviePipelinePrimaryConfig to find valid config paths.");
    }

    TArray<FString> SpatialNames = { TEXT("SpatialSampleCount"), TEXT("SpatialSamples"), TEXT("AntiAliasingCount") };
    TArray<FString> TemporalNames = { TEXT("TemporalSampleCount"), TEXT("TemporalSamples"), TEXT("TemporalSubSamples") };

    bool bSpatialSet = SetIntPropertyOnObject(Config, SpatialNames, Spatial);
    bool bTemporalSet = SetIntPropertyOnObject(Config, TemporalNames, Temporal);

    // Search settings sub-objects
    if (!bSpatialSet || !bTemporalSet)
    {
        TArray<UObject*> Settings = GetConfigSettings(Config);
        for (UObject* Setting : Settings)
        {
            if (!bSpatialSet) bSpatialSet = SetIntPropertyOnObject(Setting, SpatialNames, Spatial);
            if (!bTemporalSet) bTemporalSet = SetIntPropertyOnObject(Setting, TemporalNames, Temporal);
            if (bSpatialSet && bTemporalSet) break;
        }
    }

    if (bSpatialSet || bTemporalSet)
    {
        Config->MarkPackageDirty();
        if (!bSpatialSet || !bTemporalSet)
        {
            UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: SetRenderAntiAliasing only partially succeeded (spatial=%s, temporal=%s) on %s"),
                bSpatialSet ? TEXT("set") : TEXT("not found"),
                bTemporalSet ? TEXT("set") : TEXT("not found"),
                *ConfigPath);
        }
        return UCLI_BOOL_OK();
    }

    return UCLI_BOOL_FAIL("Could not find anti-aliasing properties on config: %s (class: %s)", *ConfigPath, *Config->GetClass()->GetName())
        .Hint("Use unreal_discover with describeProperties=true on the config to inspect available properties. Then use unreal_write_property as a fallback.");
}

FString UUCLIRenderLibrary::ListRenderConfigs()
{
    FAssetRegistryModule& ARModule = FModuleManager::LoadModuleChecked<FAssetRegistryModule>("AssetRegistry");
    TArray<FAssetData> Assets;
    ARModule.Get().GetAssetsByPath(FName(TEXT("/Game")), Assets, true);
    TArray<FString> Configs;
    for (const FAssetData& Asset : Assets)
    {
        if (Asset.AssetClassPath.GetAssetName().ToString().Contains(TEXT("MoviePipeline")))
        { Configs.Add(Asset.GetObjectPathString()); }
    }
    return UCLI_OK(FString::Join(Configs, TEXT(",")));
}
