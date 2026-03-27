#include "Asset/UCLIAssetLibrary.h"

#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "AutomatedAssetImportData.h"
#include "IAssetTools.h"
#include "ObjectTools.h"
#include "UObject/SavePackage.h"
#include "FileHelpers.h"
#include "Editor.h"
#include "AssetExportTask.h"
#include "Exporters/Exporter.h"
#include "Misc/FileHelper.h"
#include "HAL/FileManager.h"
#include "UObject/ObjectRedirector.h"
#include "AssetRegistry/AssetData.h"
#include "UCLIResponse.h"

bool UUCLIAssetLibrary::DeleteAsset(const FString& AssetPath)
{
    UObject* Asset = LoadObject<UObject>(nullptr, *AssetPath);
    if (!Asset)
    {
        return UCLI_BOOL_FAIL("Could not find asset %s", *AssetPath)
            .Hint("Check the path format: /Game/Folder/AssetName");
    }

    TArray<UObject*> ObjectsToDelete;
    ObjectsToDelete.Add(Asset);

    int32 Deleted = ObjectTools::ForceDeleteObjects(ObjectsToDelete, false);
    if (Deleted <= 0)
    {
        return UCLI_BOOL_FAIL("Failed to delete asset %s", *AssetPath)
            .Hint("The asset may be referenced by other assets. Check for dependencies");
    }
    return UCLI_BOOL_OK();
}

bool UUCLIAssetLibrary::RenameAsset(const FString& AssetPath, const FString& NewPath)
{
    UObject* Asset = LoadObject<UObject>(nullptr, *AssetPath);
    if (!Asset)
    {
        return UCLI_BOOL_FAIL("Could not find asset %s", *AssetPath)
            .Hint("Use FindAssets to search for assets by name or class");
    }

    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();

    // Parse destination package path and name
    FString DestPackagePath;
    FString DestName;
    NewPath.Split(TEXT("/"), &DestPackagePath, &DestName, ESearchCase::IgnoreCase, ESearchDir::FromEnd);

    TArray<FAssetRenameData> RenameData;
    RenameData.Emplace(Asset, DestPackagePath, DestName);

    if (!AssetTools.RenameAssets(RenameData))
    {
        return UCLI_BOOL_FAIL("Failed to rename asset %s to %s", *AssetPath, *NewPath)
            .Hint("Check the path format: /Game/Folder/AssetName");
    }
    return UCLI_BOOL_OK();
}

FString UUCLIAssetLibrary::DuplicateAsset(const FString& AssetPath, const FString& NewPackagePath, const FString& NewName)
{
    UObject* Asset = LoadObject<UObject>(nullptr, *AssetPath);
    if (!Asset)
    {
        return UCLI_FAIL("Could not find asset %s", *AssetPath)
            .Hint("Ensure the source asset exists before duplicating");
    }

    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();

    UObject* NewAsset = AssetTools.DuplicateAsset(NewName, NewPackagePath, Asset);
    if (!NewAsset)
    {
        return UCLI_FAIL("Failed to duplicate asset %s to %s/%s", *AssetPath, *NewPackagePath, *NewName)
            .Hint("Check the path format: /Game/Folder/AssetName");
    }

    return UCLI_OK(NewAsset->GetPathName());
}

FString UUCLIAssetLibrary::FindAssets(const FString& SearchQuery, const FString& ClassFilter)
{
    IAssetRegistry& AssetRegistry = FModuleManager::LoadModuleChecked<FAssetRegistryModule>("AssetRegistry").Get();

    FARFilter Filter;
    if (!ClassFilter.IsEmpty())
    {
        Filter.ClassPaths.Add(FTopLevelAssetPath(TEXT("/Script/Engine"), *ClassFilter));
    }

    // Search by package path if it starts with /
    if (SearchQuery.StartsWith(TEXT("/")))
    {
        Filter.PackagePaths.Add(FName(*SearchQuery));
        Filter.bRecursivePaths = true;
    }

    TArray<FAssetData> AssetDataList;
    AssetRegistry.GetAssets(Filter, AssetDataList);

    // If we have a name-based search query (not a path), filter by name
    TArray<FString> Results;
    for (const FAssetData& Data : AssetDataList)
    {
        if (SearchQuery.StartsWith(TEXT("/")) || Data.AssetName.ToString().Contains(SearchQuery))
        {
            Results.Add(Data.GetObjectPathString());
        }
    }

    // If no filter produced results, try a broader name-based search
    if (Results.Num() == 0 && !SearchQuery.StartsWith(TEXT("/")))
    {
        FARFilter BroadFilter;
        if (!ClassFilter.IsEmpty())
        {
            BroadFilter.ClassPaths.Add(FTopLevelAssetPath(TEXT("/Script/Engine"), *ClassFilter));
        }
        BroadFilter.bRecursivePaths = true;
        BroadFilter.PackagePaths.Add(FName(TEXT("/Game")));

        AssetDataList.Empty();
        AssetRegistry.GetAssets(BroadFilter, AssetDataList);

        for (const FAssetData& Data : AssetDataList)
        {
            if (Data.AssetName.ToString().Contains(SearchQuery))
            {
                Results.Add(Data.GetObjectPathString());
            }
        }
    }

    return UCLI_OK(FString::Join(Results, TEXT(",")));
}

FString UUCLIAssetLibrary::GetAssetClass(const FString& AssetPath)
{
    IAssetRegistry& AssetRegistry = FModuleManager::LoadModuleChecked<FAssetRegistryModule>("AssetRegistry").Get();

    FAssetData AssetData = AssetRegistry.GetAssetByObjectPath(FSoftObjectPath(AssetPath));
    if (!AssetData.IsValid())
    {
        // Try loading directly
        UObject* Asset = LoadObject<UObject>(nullptr, *AssetPath);
        if (Asset)
        {
            return UCLI_OK(Asset->GetClass()->GetName());
        }
        return UCLI_FAIL("Could not find asset %s", *AssetPath)
            .Hint("Check the path format: /Game/Folder/AssetName");
    }

    return UCLI_OK(AssetData.AssetClassPath.GetAssetName().ToString());
}

bool UUCLIAssetLibrary::CreateFolder(const FString& FolderPath)
{
    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();

    // Create the folder on disk
    FString DiskPath = FPackageName::LongPackageNameToFilename(FolderPath);
    IFileManager& FileManager = IFileManager::Get();

    if (FileManager.DirectoryExists(*DiskPath))
    {
        return UCLI_BOOL_OK(); // Already exists
    }

    if (!FileManager.MakeDirectory(*DiskPath, true))
    {
        return UCLI_BOOL_FAIL("Failed to create folder %s", *FolderPath)
            .Hint("Check the path format: /Game/Folder/SubFolder");
    }
    return UCLI_BOOL_OK();
}

bool UUCLIAssetLibrary::FixupRedirectors(const FString& FolderPath)
{
    IAssetRegistry& AssetRegistry = FModuleManager::LoadModuleChecked<FAssetRegistryModule>("AssetRegistry").Get();

    FARFilter Filter;
    Filter.bRecursivePaths = true;
    Filter.PackagePaths.Add(FName(*FolderPath));
    Filter.ClassPaths.Add(UObjectRedirector::StaticClass()->GetClassPathName());

    TArray<FAssetData> RedirectorData;
    AssetRegistry.GetAssets(Filter, RedirectorData);

    if (RedirectorData.Num() == 0)
    {
        UE_LOG(LogTemp, Log, TEXT("UCLIBridge: No redirectors found in %s"), *FolderPath);
        return UCLI_BOOL_OK();
    }

    TArray<UObjectRedirector*> Redirectors;
    for (const FAssetData& Data : RedirectorData)
    {
        UObjectRedirector* Redirector = Cast<UObjectRedirector>(Data.GetAsset());
        if (Redirector)
        {
            Redirectors.Add(Redirector);
        }
    }

    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();
    AssetTools.FixupReferencers(Redirectors);

    return UCLI_BOOL_OK();
}

FString UUCLIAssetLibrary::ImportAsset(const FString& FilePath, const FString& DestinationPath)
{
    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();

    UAutomatedAssetImportData* ImportData = NewObject<UAutomatedAssetImportData>();
    ImportData->bReplaceExisting = true;
    ImportData->DestinationPath = DestinationPath;
    ImportData->Filenames.Add(FilePath);

    TArray<UObject*> ImportedAssets = AssetTools.ImportAssetsAutomated(ImportData);
    if (ImportedAssets.Num() > 0 && ImportedAssets[0])
    {
        return UCLI_OK(ImportedAssets[0]->GetPathName());
    }

    return UCLI_FAIL("Failed to import %s", *FilePath)
        .Hint("Check that the file exists on disk and the destination path is valid: /Game/Folder");
}

bool UUCLIAssetLibrary::ExportAsset(const FString& AssetPath, const FString& DestinationFilePath)
{
    UObject* Asset = LoadObject<UObject>(nullptr, *AssetPath);
    if (!Asset)
    {
        return UCLI_BOOL_FAIL("Could not find asset %s", *AssetPath)
            .Hint("Use FindAssets to search for assets by name or class");
    }

    UAssetExportTask* ExportTask = NewObject<UAssetExportTask>();
    ExportTask->Object = Asset;
    ExportTask->Filename = DestinationFilePath;
    ExportTask->bSelected = false;
    ExportTask->bReplaceIdentical = true;
    ExportTask->bPrompt = false;
    ExportTask->bAutomated = true;

    // Find a suitable exporter
    UExporter* Exporter = UExporter::FindExporter(Asset, *FPaths::GetExtension(DestinationFilePath));
    if (Exporter)
    {
        ExportTask->Exporter = Exporter;
    }

    if (!UExporter::RunAssetExportTask(ExportTask))
    {
        return UCLI_BOOL_FAIL("Failed to export asset %s to %s", *AssetPath, *DestinationFilePath)
            .Hint("Check that the destination directory exists and the file extension is supported");
    }
    return UCLI_BOOL_OK();
}

bool UUCLIAssetLibrary::SaveAsset(const FString& AssetPath)
{
    UObject* Asset = LoadObject<UObject>(nullptr, *AssetPath);
    if (!Asset)
    {
        return UCLI_BOOL_FAIL("Could not find asset %s", *AssetPath)
            .Hint("Check the path format: /Game/Folder/AssetName");
    }

    UPackage* Package = Asset->GetPackage();
    if (!Package)
    {
        return UCLI_BOOL_FAIL("Could not get package for asset %s", *AssetPath)
            .Hint("The asset may not be properly loaded");
    }

    FString PackageFileName = FPackageName::LongPackageNameToFilename(
        Package->GetName(), FPackageName::GetAssetPackageExtension());

    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;

    bool bSaved = UPackage::SavePackage(Package, Asset, *PackageFileName, SaveArgs);
    if (!bSaved)
    {
        return UCLI_BOOL_FAIL("Failed to save asset %s", *AssetPath)
            .Hint("The asset or its package may be read-only or locked");
    }
    return UCLI_BOOL_OK();
}
