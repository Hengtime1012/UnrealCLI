#include "Render/UCLIRenderLibrary.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "UCLIResponse.h"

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
    return UCLI_BOOL_FAIL("SetRenderResolution is not yet implemented — use property access via Remote Control instead")
        .Hint("Use FindAssets with ClassFilter=MoviePipelinePrimaryConfig to find existing render configs");
}

bool UUCLIRenderLibrary::SetRenderOutputFormat(const FString& ConfigPath, const FString& Format)
{
    return UCLI_BOOL_FAIL("SetRenderOutputFormat is not yet implemented")
        .Hint("Valid output formats: PNG, JPG, EXR, BMP. Use FindAssets with ClassFilter=MoviePipelinePrimaryConfig to find existing render configs.");
}

bool UUCLIRenderLibrary::SetRenderAntiAliasing(const FString& ConfigPath, int32 Spatial, int32 Temporal)
{
    return UCLI_BOOL_FAIL("SetRenderAntiAliasing is not yet implemented")
        .Hint("Use FindAssets with ClassFilter=MoviePipelinePrimaryConfig to find existing render configs");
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
