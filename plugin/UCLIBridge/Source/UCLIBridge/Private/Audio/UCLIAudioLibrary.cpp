#include "Audio/UCLIAudioLibrary.h"

#include "Sound/SoundCue.h"
#include "Sound/SoundAttenuation.h"
#include "Sound/SoundClass.h"
#include "Sound/SoundMix.h"
#include "Sound/SoundConcurrency.h"
#include "Sound/ReverbEffect.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "UCLIResponse.h"

// Helper: find a factory whose GetSupportedClass() matches the target class,
// then call IAssetTools::CreateAsset().  Returns the new asset path or empty string.
static FString CreateAudioAssetViaFactory(UClass* TargetClass, const FString& PackagePath, const FString& AssetName)
{
    FAssetToolsModule& AssetToolsModule = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools");
    IAssetTools& AssetTools = AssetToolsModule.Get();

    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* MatchedFactory = nullptr;
    for (UFactory* Factory : Factories)
    {
        if (Factory && Factory->GetSupportedClass() == TargetClass)
        {
            MatchedFactory = Factory;
            break;
        }
    }

    if (!MatchedFactory)
    {
        return FString();
    }

    UObject* NewAsset = AssetTools.CreateAsset(AssetName, UCLISanitizePath(PackagePath), TargetClass, MatchedFactory);
    if (!NewAsset)
    {
        return FString();
    }

    return NewAsset->GetPathName();
}

// Helper: create a simple audio asset via NewObject (for types that don't need a factory).
static FString CreateSimpleAudioAsset(UClass* TargetClass, const FString& PackagePath, const FString& AssetName)
{
    FString FullPath = PackagePath / AssetName;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return FString();
    }

    UObject* NewAsset = NewObject<UObject>(Package, TargetClass, *AssetName, RF_Public | RF_Standalone);
    if (!NewAsset)
    {
        return FString();
    }

    FAssetRegistryModule::AssetCreated(NewAsset);
    NewAsset->MarkPackageDirty();
    return NewAsset->GetPathName();
}

FString UUCLIAudioLibrary::CreateMetaSoundSource(const FString& PackagePath, const FString& Name)
{
    // MetaSoundSource requires its own factory for proper initialization.
    // Search all registered factories for one that supports MetaSoundSource.
    FAssetToolsModule& AssetToolsModule = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools");
    IAssetTools& AssetTools = AssetToolsModule.Get();

    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* MetaSoundFactory = nullptr;
    for (UFactory* Factory : Factories)
    {
        if (!Factory) continue;
        UClass* Supported = Factory->GetSupportedClass();
        if (Supported && Supported->GetName().Contains(TEXT("MetaSoundSource")))
        {
            MetaSoundFactory = Factory;
            break;
        }
    }

    if (!MetaSoundFactory)
    {
        return UCLI_FAIL("Could not find MetaSoundSource factory. Ensure the MetaSound plugin is enabled")
            .Hint("Enable the MetaSound plugin in Edit > Plugins, then restart the editor");
    }

    UObject* NewAsset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), MetaSoundFactory->GetSupportedClass(), MetaSoundFactory);
    if (!NewAsset)
    {
        return UCLI_FAIL("Failed to create MetaSoundSource %s", *Name)
            .Hint("Ensure the package path is valid, e.g. /Game/Audio");
    }

    return UCLI_OK(NewAsset->GetPathName());
}

FString UUCLIAudioLibrary::CreateSoundCue(const FString& PackagePath, const FString& Name)
{
    FString Result = CreateAudioAssetViaFactory(USoundCue::StaticClass(), PackagePath, Name);
    if (Result.IsEmpty())
    {
        return UCLI_FAIL("Failed to create SoundCue %s", *Name)
            .Hint("Use FindAssets with ClassFilter=SoundCue to check for existing sound cues");
    }
    return UCLI_OK(Result);
}

FString UUCLIAudioLibrary::CreateSoundAttenuation(const FString& PackagePath, const FString& Name)
{
    // USoundAttenuation may not have a registered factory; fall back to NewObject.
    FString Result = CreateAudioAssetViaFactory(USoundAttenuation::StaticClass(), PackagePath, Name);
    if (Result.IsEmpty())
    {
        Result = CreateSimpleAudioAsset(USoundAttenuation::StaticClass(), PackagePath, Name);
    }
    if (Result.IsEmpty())
    {
        return UCLI_FAIL("Failed to create SoundAttenuation %s", *Name)
            .Hint("Ensure the package path is valid, e.g. /Game/Audio");
    }
    return UCLI_OK(Result);
}

FString UUCLIAudioLibrary::CreateSoundClass(const FString& PackagePath, const FString& Name)
{
    FString Result = CreateAudioAssetViaFactory(USoundClass::StaticClass(), PackagePath, Name);
    if (Result.IsEmpty())
    {
        Result = CreateSimpleAudioAsset(USoundClass::StaticClass(), PackagePath, Name);
    }
    if (Result.IsEmpty())
    {
        return UCLI_FAIL("Failed to create SoundClass %s", *Name)
            .Hint("Ensure the package path is valid, e.g. /Game/Audio");
    }
    return UCLI_OK(Result);
}

FString UUCLIAudioLibrary::CreateSoundMix(const FString& PackagePath, const FString& Name)
{
    FString Result = CreateAudioAssetViaFactory(USoundMix::StaticClass(), PackagePath, Name);
    if (Result.IsEmpty())
    {
        Result = CreateSimpleAudioAsset(USoundMix::StaticClass(), PackagePath, Name);
    }
    if (Result.IsEmpty())
    {
        return UCLI_FAIL("Failed to create SoundMix %s", *Name)
            .Hint("Ensure the package path is valid, e.g. /Game/Audio");
    }
    return UCLI_OK(Result);
}

FString UUCLIAudioLibrary::CreateSoundConcurrency(const FString& PackagePath, const FString& Name)
{
    FString Result = CreateAudioAssetViaFactory(USoundConcurrency::StaticClass(), PackagePath, Name);
    if (Result.IsEmpty())
    {
        Result = CreateSimpleAudioAsset(USoundConcurrency::StaticClass(), PackagePath, Name);
    }
    if (Result.IsEmpty())
    {
        return UCLI_FAIL("Failed to create SoundConcurrency %s", *Name)
            .Hint("Ensure the package path is valid, e.g. /Game/Audio");
    }
    return UCLI_OK(Result);
}

FString UUCLIAudioLibrary::CreateReverbEffect(const FString& PackagePath, const FString& Name)
{
    FString Result = CreateAudioAssetViaFactory(UReverbEffect::StaticClass(), PackagePath, Name);
    if (Result.IsEmpty())
    {
        Result = CreateSimpleAudioAsset(UReverbEffect::StaticClass(), PackagePath, Name);
    }
    if (Result.IsEmpty())
    {
        return UCLI_FAIL("Failed to create ReverbEffect %s", *Name)
            .Hint("Ensure the package path is valid, e.g. /Game/Audio");
    }
    return UCLI_OK(Result);
}
