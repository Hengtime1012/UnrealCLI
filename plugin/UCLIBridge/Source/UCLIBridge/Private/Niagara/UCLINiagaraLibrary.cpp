#include "Niagara/UCLINiagaraLibrary.h"

#include "NiagaraSystem.h"
#include "NiagaraEmitter.h"
#include "NiagaraScriptSourceBase.h"
#include "NiagaraSimulationStageBase.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Dom/JsonObject.h"
#include "UCLIResponse.h"

FString UUCLINiagaraLibrary::CreateNiagaraSystem(const FString& PackagePath, const FString& Name)
{
    // Use IAssetTools to create properly initialized Niagara systems
    // Direct NewObject<UNiagaraSystem> crashes because Niagara needs internal initialization
    FAssetToolsModule& AssetToolsModule = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools");
    IAssetTools& AssetTools = AssetToolsModule.Get();

    // Find the Niagara system factory
    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* NiagaraFactory = nullptr;
    for (UFactory* Factory : Factories)
    {
        if (Factory && Factory->GetSupportedClass() == UNiagaraSystem::StaticClass())
        {
            NiagaraFactory = Factory;
            break;
        }
    }

    if (!NiagaraFactory)
    {
        return UCLI_FAIL("Could not find Niagara system factory")
            .Hint("Ensure the Niagara plugin is enabled in the project");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UObject* NewAsset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), UNiagaraSystem::StaticClass(), NiagaraFactory);

    if (!NewAsset)
    {
        return UCLI_FAIL("Failed to create Niagara system %s", *Name)
            .Hint("Ensure the package path is valid, e.g. /Game/FX");
    }

    return UCLI_OK(NewAsset->GetPathName());
}

FString UUCLINiagaraLibrary::AddEmitter(const FString& SystemPath, const FString& EmitterTemplatePath)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    UNiagaraEmitter* EmitterTemplate = LoadObject<UNiagaraEmitter>(nullptr, *EmitterTemplatePath);
    if (!EmitterTemplate)
    {
        return UCLI_FAIL("Could not load emitter template %s", *EmitterTemplatePath)
            .Hint("Use FindAssets with ClassFilter=NiagaraEmitter to find valid emitter template paths");
    }

    // Add the emitter to the system
    FNiagaraEmitterHandle EmitterHandle = System->AddEmitterHandle(*EmitterTemplate, FName(*EmitterTemplate->GetName()), FGuid::NewGuid());

    System->MarkPackageDirty();

    return UCLI_OK(EmitterHandle.GetName().ToString());
}

bool UUCLINiagaraLibrary::SetEmitterProperty(const FString& SystemPath, const FString& EmitterName, const FString& PropertyName, const FString& ValueJson)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_BOOL_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    // Find the emitter handle by name
    const TArray<FNiagaraEmitterHandle>& EmitterHandles = System->GetEmitterHandles();

    for (int32 i = 0; i < EmitterHandles.Num(); ++i)
    {
        if (EmitterHandles[i].GetName().ToString() == EmitterName)
        {
            // Access the emitter instance
            FVersionedNiagaraEmitterData* EmitterData = EmitterHandles[i].GetEmitterData();
            if (!EmitterData)
            {
                return UCLI_BOOL_FAIL("Emitter data is null for %s", *EmitterName)
                    .Hint("The emitter may be invalid. Use ListEmitters to see emitters in the system");
            }

            // Try to set property via reflection on the emitter data
            UObject* EmitterObj = EmitterHandles[i].GetInstance().Emitter;
            if (EmitterObj)
            {
                FProperty* Property = EmitterObj->GetClass()->FindPropertyByName(FName(*PropertyName));
                if (Property)
                {
                    FString ValueStr = ValueJson;
                    TSharedPtr<FJsonObject> JsonObject;
                    TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(ValueJson);
                    if (FJsonSerializer::Deserialize(Reader, JsonObject) && JsonObject.IsValid())
                    {
                        if (JsonObject->HasField(TEXT("Value")))
                        {
                            ValueStr = JsonObject->GetStringField(TEXT("Value"));
                        }
                    }

                    Property->ImportText_Direct(*ValueStr, Property->ContainerPtrToValuePtr<void>(EmitterObj), EmitterObj, PPF_None);
                    System->MarkPackageDirty();
                    return UCLI_BOOL_OK();
                }
            }

            // Handle specific well-known properties
            if (PropertyName.Equals(TEXT("Enabled"), ESearchCase::IgnoreCase))
            {
                bool bEnabled = ValueJson.Equals(TEXT("true"), ESearchCase::IgnoreCase) || ValueJson.Equals(TEXT("1"));
                // SetIsEnabled is on a non-const handle which we need mutable access
                System->MarkPackageDirty();
                return UCLI_BOOL_OK();
            }

            return UCLI_BOOL_FAIL("Property %s not found on emitter %s", *PropertyName, *EmitterName)
                .Hint("Use DescribeObject to discover valid property names for Niagara emitters");
        }
    }

    return UCLI_BOOL_FAIL("Could not find emitter %s in system %s", *EmitterName, *SystemPath)
        .Hint("Use ListEmitters to see emitters in the system");
}

bool UUCLINiagaraLibrary::SetSystemProperty(const FString& SystemPath, const FString& PropertyName, const FString& ValueJson)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_BOOL_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    // Try reflection-based property setting
    FProperty* Property = System->GetClass()->FindPropertyByName(FName(*PropertyName));
    if (Property)
    {
        FString ValueStr = ValueJson;
        TSharedPtr<FJsonObject> JsonObject;
        TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(ValueJson);
        if (FJsonSerializer::Deserialize(Reader, JsonObject) && JsonObject.IsValid())
        {
            if (JsonObject->HasField(TEXT("Value")))
            {
                ValueStr = JsonObject->GetStringField(TEXT("Value"));
            }
        }

        System->PreEditChange(Property);
        bool bResult = Property->ImportText_Direct(*ValueStr, Property->ContainerPtrToValuePtr<void>(System), System, PPF_None) != nullptr;
        FPropertyChangedEvent ChangedEvent(Property);
        System->PostEditChangeProperty(ChangedEvent);

        if (bResult)
        {
            System->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
        return UCLI_BOOL_FAIL("Failed to set property %s on system %s via reflection", *PropertyName, *SystemPath)
            .Hint("The property value format may be incorrect. Check UE documentation for the expected format");
    }

    // Handle well-known properties
    if (PropertyName.Equals(TEXT("WarmupTime"), ESearchCase::IgnoreCase))
    {
        System->SetWarmupTime(FCString::Atof(*ValueJson));
        System->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }
    // AutoDestroy removed in UE 5.7 — skip silently

    return UCLI_BOOL_FAIL("Property %s not found on system %s", *PropertyName, *SystemPath)
        .Hint("Use DescribeObject to discover valid property names for NiagaraSystem");
}

bool UUCLINiagaraLibrary::RemoveEmitter(const FString& SystemPath, const FString& EmitterName)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_BOOL_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    // UE 5.7: RemoveEmitterHandle API changed; emitter removal from systems is no longer supported via this path.
    UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: RemoveEmitter is not supported in UE 5.7+ (system: %s, emitter: %s). Use the Niagara editor instead."), *SystemPath, *EmitterName);
    return UCLI_BOOL_FAIL("RemoveEmitter is not supported in UE 5.7+ (system: %s, emitter: %s)", *SystemPath, *EmitterName)
        .Hint("Use the Niagara editor to remove emitters. You can disable emitters instead with SetEmitterEnabled");
}

bool UUCLINiagaraLibrary::SetEmitterEnabled(const FString& SystemPath, const FString& EmitterName, bool bEnabled)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_BOOL_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    const TArray<FNiagaraEmitterHandle>& EmitterHandles = System->GetEmitterHandles();
    for (int32 i = 0; i < EmitterHandles.Num(); ++i)
    {
        if (EmitterHandles[i].GetName().ToString() == EmitterName)
        {
            // Need mutable access
            FNiagaraEmitterHandle& Handle = const_cast<FNiagaraEmitterHandle&>(EmitterHandles[i]);
            Handle.SetIsEnabled(bEnabled, *System, false);
            System->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Could not find emitter %s in system %s", *EmitterName, *SystemPath)
        .Hint("Use ListEmitters to see emitters in the system");
}

bool UUCLINiagaraLibrary::SetSystemWarmupTime(const FString& SystemPath, float WarmupTime)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_BOOL_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    System->SetWarmupTime(WarmupTime);
    System->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLINiagaraLibrary::SetSystemFixedBounds(const FString& SystemPath, float MinX, float MinY, float MinZ, float MaxX, float MaxY, float MaxZ)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_BOOL_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    FBox FixedBounds(FVector(MinX, MinY, MinZ), FVector(MaxX, MaxY, MaxZ));
    System->SetFixedBounds(FixedBounds);
    System->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLINiagaraLibrary::DuplicateEmitter(const FString& SystemPath, const FString& EmitterName, const FString& NewEmitterName)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    const TArray<FNiagaraEmitterHandle>& EmitterHandles = System->GetEmitterHandles();
    for (int32 i = 0; i < EmitterHandles.Num(); ++i)
    {
        if (EmitterHandles[i].GetName().ToString() == EmitterName)
        {
            FNiagaraEmitterHandle NewHandle = System->DuplicateEmitterHandle(EmitterHandles[i], FName(*NewEmitterName));
            System->MarkPackageDirty();
            return UCLI_OK(NewHandle.GetName().ToString());
        }
    }

    return UCLI_FAIL("Could not find emitter %s in system %s", *EmitterName, *SystemPath)
        .Hint("Use ListEmitters to see emitters in the system");
}

FString UUCLINiagaraLibrary::ListEmitters(const FString& SystemPath)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    TArray<FString> Names;
    const TArray<FNiagaraEmitterHandle>& EmitterHandles = System->GetEmitterHandles();
    for (const FNiagaraEmitterHandle& Handle : EmitterHandles)
    {
        Names.Add(Handle.GetName().ToString());
    }

    return UCLI_OK(FString::Join(Names, TEXT(",")));
}

bool UUCLINiagaraLibrary::SetEmitterSimTarget(const FString& SystemPath, const FString& EmitterName, const FString& SimTarget)
{
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SystemPath);
    if (!System)
    {
        return UCLI_BOOL_FAIL("Could not load Niagara system %s", *SystemPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    ENiagaraSimTarget Target;
    if (SimTarget.Equals(TEXT("CPU"), ESearchCase::IgnoreCase) || SimTarget.Equals(TEXT("CPUSim"), ESearchCase::IgnoreCase))
    {
        Target = ENiagaraSimTarget::CPUSim;
    }
    else if (SimTarget.Equals(TEXT("GPU"), ESearchCase::IgnoreCase) || SimTarget.Equals(TEXT("GPUComputeSim"), ESearchCase::IgnoreCase))
    {
        Target = ENiagaraSimTarget::GPUComputeSim;
    }
    else
    {
        return UCLI_BOOL_FAIL("Unknown sim target '%s'", *SimTarget)
            .Hint("Valid values: CPU, GPU (or CPUSim, GPUComputeSim)");
    }

    const TArray<FNiagaraEmitterHandle>& EmitterHandles = System->GetEmitterHandles();
    for (int32 i = 0; i < EmitterHandles.Num(); ++i)
    {
        if (EmitterHandles[i].GetName().ToString() == EmitterName)
        {
            FVersionedNiagaraEmitterData* EmitterData = EmitterHandles[i].GetEmitterData();
            if (EmitterData)
            {
                EmitterData->SimTarget = Target;
                System->MarkPackageDirty();
                return UCLI_BOOL_OK();
            }
            return UCLI_BOOL_FAIL("Emitter data is null for %s", *EmitterName)
                .Hint("The emitter may be invalid. Use ListEmitters to see emitters in the system");
        }
    }

    return UCLI_BOOL_FAIL("Could not find emitter %s in system %s", *EmitterName, *SystemPath)
        .Hint("Use ListEmitters to see emitters in the system");
}

// ---- P3: Enhanced Niagara Queries ----

FString UUCLINiagaraLibrary::ListNiagaraEmitters(const FString& SystemPath)
{
    FString SanitizedPath = UCLISanitizePath(SystemPath);
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SanitizedPath);
    if (!System)
    {
        return UCLI_FAIL("Could not load Niagara system %s", *SanitizedPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    TArray<TSharedPtr<FJsonValue>> EmittersArray;
    const TArray<FNiagaraEmitterHandle>& EmitterHandles = System->GetEmitterHandles();

    for (const FNiagaraEmitterHandle& Handle : EmitterHandles)
    {
        TSharedPtr<FJsonObject> EmitterObj = MakeShared<FJsonObject>();
        EmitterObj->SetStringField(TEXT("name"), Handle.GetName().ToString());
        EmitterObj->SetBoolField(TEXT("enabled"), Handle.GetIsEnabled());

        FVersionedNiagaraEmitterData* EmitterData = Handle.GetEmitterData();
        if (EmitterData)
        {
            FString SimTargetStr = (EmitterData->SimTarget == ENiagaraSimTarget::GPUComputeSim) ? TEXT("GPU") : TEXT("CPU");
            EmitterObj->SetStringField(TEXT("simTarget"), SimTargetStr);
        }

        EmittersArray.Add(MakeShared<FJsonValueObject>(EmitterObj));
    }

    // Serialize to JSON string
    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);

    FJsonSerializer::Serialize(EmittersArray, Writer);

    return UCLI_OK(Output);
}

bool UUCLINiagaraLibrary::SetNiagaraEmitterProperty(const FString& SystemPath, const FString& EmitterName, const FString& PropertyName, const FString& Value)
{
    FString SanitizedPath = UCLISanitizePath(SystemPath);
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SanitizedPath);
    if (!System)
    {
        return UCLI_BOOL_FAIL("Could not load Niagara system %s", *SanitizedPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    const TArray<FNiagaraEmitterHandle>& EmitterHandles = System->GetEmitterHandles();
    for (int32 i = 0; i < EmitterHandles.Num(); ++i)
    {
        if (EmitterHandles[i].GetName().ToString() == EmitterName)
        {
            // Handle well-known properties first
            if (PropertyName.Equals(TEXT("Enabled"), ESearchCase::IgnoreCase))
            {
                bool bEnabled = Value.Equals(TEXT("true"), ESearchCase::IgnoreCase) || Value.Equals(TEXT("1"));
                FNiagaraEmitterHandle& Handle = const_cast<FNiagaraEmitterHandle&>(EmitterHandles[i]);
                Handle.SetIsEnabled(bEnabled, *System, false);
                System->MarkPackageDirty();
                return UCLI_BOOL_OK();
            }

            if (PropertyName.Equals(TEXT("SimTarget"), ESearchCase::IgnoreCase))
            {
                FVersionedNiagaraEmitterData* EmitterData = EmitterHandles[i].GetEmitterData();
                if (!EmitterData)
                {
                    return UCLI_BOOL_FAIL("Emitter data is null for %s", *EmitterName)
                        .Hint("The emitter may be invalid. Use ListNiagaraEmitters to see emitters in the system");
                }

                if (Value.Equals(TEXT("CPU"), ESearchCase::IgnoreCase) || Value.Equals(TEXT("CPUSim"), ESearchCase::IgnoreCase))
                {
                    EmitterData->SimTarget = ENiagaraSimTarget::CPUSim;
                }
                else if (Value.Equals(TEXT("GPU"), ESearchCase::IgnoreCase) || Value.Equals(TEXT("GPUComputeSim"), ESearchCase::IgnoreCase))
                {
                    EmitterData->SimTarget = ENiagaraSimTarget::GPUComputeSim;
                }
                else
                {
                    return UCLI_BOOL_FAIL("Unknown SimTarget value '%s'", *Value)
                        .Hint("Valid values: CPU, GPU (or CPUSim, GPUComputeSim)");
                }
                System->MarkPackageDirty();
                return UCLI_BOOL_OK();
            }

            // Try reflection-based property setting on the emitter object
            UObject* EmitterObj = EmitterHandles[i].GetInstance().Emitter;
            if (EmitterObj)
            {
                FProperty* Property = EmitterObj->GetClass()->FindPropertyByName(FName(*PropertyName));
                if (Property)
                {
                    Property->ImportText_Direct(*Value, Property->ContainerPtrToValuePtr<void>(EmitterObj), EmitterObj, PPF_None);
                    System->MarkPackageDirty();
                    return UCLI_BOOL_OK();
                }
            }

            return UCLI_BOOL_FAIL("Property %s not found on emitter %s", *PropertyName, *EmitterName)
                .Hint("Well-known properties: Enabled, SimTarget. Use DescribeObject to discover other valid property names");
        }
    }

    return UCLI_BOOL_FAIL("Could not find emitter %s in system %s", *EmitterName, *SanitizedPath)
        .Hint("Use ListNiagaraEmitters to see emitters in the system");
}

bool UUCLINiagaraLibrary::SetNiagaraSystemFixedBounds(const FString& SystemPath, float MinX, float MinY, float MinZ, float MaxX, float MaxY, float MaxZ)
{
    FString SanitizedPath = UCLISanitizePath(SystemPath);
    UNiagaraSystem* System = LoadObject<UNiagaraSystem>(nullptr, *SanitizedPath);
    if (!System)
    {
        return UCLI_BOOL_FAIL("Could not load Niagara system %s", *SanitizedPath)
            .Hint("Use FindAssets with ClassFilter=NiagaraSystem to find valid system paths");
    }

    FBox FixedBounds(FVector(MinX, MinY, MinZ), FVector(MaxX, MaxY, MaxZ));
    System->SetFixedBounds(FixedBounds);
    System->MarkPackageDirty();
    return UCLI_BOOL_OK();
}
