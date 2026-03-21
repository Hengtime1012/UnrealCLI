#include "PCG/UCLIPCGLibrary.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "Editor.h"
#include "EngineUtils.h"
#include "UCLIResponse.h"

// PCG functions use IAssetTools factory pattern to avoid linking PCG module directly

FString UUCLIPCGLibrary::CreatePCGGraph(const FString& PackagePath, const FString& Name)
{
    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();
    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* PCGFactory = nullptr;
    for (UFactory* F : Factories)
    {
        if (F && F->GetSupportedClass() && F->GetSupportedClass()->GetName().Contains(TEXT("PCGGraph")))
        {
            PCGFactory = F;
            break;
        }
    }
    if (!PCGFactory)
    {
        return UCLI_FAIL("Could not find PCG graph factory")
            .Hint("Ensure the PCG plugin is enabled in the project");
    }
    UObject* Asset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), nullptr, PCGFactory);
    if (!Asset)
    {
        return UCLI_FAIL("Failed to create PCG graph %s at %s", *Name, *PackagePath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }
    return UCLI_OK(Asset->GetPathName());
}

FString UUCLIPCGLibrary::CreatePCGVolume(const FString& WorldName)
{
    return UCLI_FAIL("CreatePCGVolume requires PCG module")
        .Hint("Spawn a PCGVolume via EditorActorSubsystem instead");
}

FString UUCLIPCGLibrary::ListPCGNodes(const FString& PCGGraphPath)
{
    return UCLI_FAIL("ListPCGNodes requires PCG module")
        .Hint("Use FindAssets with ClassFilter=PCGGraph to find PCG graph assets");
}

bool UUCLIPCGLibrary::ExecutePCGComponent(const FString& ActorPath)
{
    return UCLI_BOOL_FAIL("ExecutePCGComponent requires PCG module")
        .Hint("Use FindAssets with ClassFilter=PCGGraph to verify the PCG graph exists");
}

bool UUCLIPCGLibrary::SetPCGGraphOnVolume(const FString& ActorPath, const FString& PCGGraphPath)
{
    return UCLI_BOOL_FAIL("SetPCGGraphOnVolume requires PCG module")
        .Hint("Use FindAssets with ClassFilter=PCGGraph to find PCG graph assets");
}

bool UUCLIPCGLibrary::CleanupPCGComponent(const FString& ActorPath)
{
    return UCLI_BOOL_FAIL("CleanupPCGComponent requires PCG module")
        .Hint("Use FindAssets with ClassFilter=PCGGraph to verify the PCG graph exists");
}

bool UUCLIPCGLibrary::SetPCGVolumeSize(const FString& ActorPath, float SizeX, float SizeY, float SizeZ)
{
    return UCLI_BOOL_FAIL("SetPCGVolumeSize requires PCG module")
        .Hint("Use FindAssets with ClassFilter=PCGGraph to verify the PCG graph exists");
}
