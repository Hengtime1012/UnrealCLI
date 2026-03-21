#include "ChooserTable/UCLIChooserTableLibrary.h"
#include "UCLIResponse.h"

#include "Chooser.h"
#include "ObjectChooser_Asset.h"
#include "BoolColumn.h"
#include "EnumColumn.h"
#include "FloatRangeColumn.h"
#include "GameplayTagColumn.h"
#include "ObjectColumn.h"
#include "RandomizeColumn.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "StructUtils/InstancedStruct.h"

FString UUCLIChooserTableLibrary::CreateChooserTable(const FString& PackagePath, const FString& Name)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UChooserTable* ChooserTable = NewObject<UChooserTable>(Package, *Name, RF_Public | RF_Standalone);
    if (!ChooserTable)
    {
        return UCLI_FAIL("Failed to create ChooserTable %s", *Name)
            .Hint("Ensure the Name contains no spaces or special characters");
    }

    FAssetRegistryModule::AssetCreated(ChooserTable);
    ChooserTable->MarkPackageDirty();

    return UCLI_OK(ChooserTable->GetPathName());
}

int32 UUCLIChooserTableLibrary::AddChooserTableRow(const FString& ChooserTablePath)
{
    UChooserTable* ChooserTable = LoadObject<UChooserTable>(nullptr, *ChooserTablePath);
    if (!ChooserTable)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Could not load ChooserTable %s"), *ChooserTablePath);
        return -1;
    }

#if WITH_EDITORONLY_DATA
    // Add a new result row with an empty asset chooser
    FInstancedStruct NewResult;
    NewResult.InitializeAs(FAssetChooser::StaticStruct());
    ChooserTable->ResultsStructs.Add(MoveTemp(NewResult));

    int32 NewRowIndex = ChooserTable->ResultsStructs.Num() - 1;

    // Ensure DisabledRows array stays in sync
    ChooserTable->DisabledRows.SetNum(ChooserTable->ResultsStructs.Num());

    ChooserTable->MarkPackageDirty();
    return NewRowIndex;
#else
    UE_LOG(LogTemp, Error, TEXT("UCLIBridge: AddChooserTableRow requires editor data"));
    return -1;
#endif
}

bool UUCLIChooserTableLibrary::SetChooserTableResult(const FString& ChooserTablePath, int32 RowIndex, const FString& ResultAssetPath)
{
    UChooserTable* ChooserTable = LoadObject<UChooserTable>(nullptr, *ChooserTablePath);
    if (!ChooserTable)
    {
        return UCLI_BOOL_FAIL("Could not load ChooserTable %s", *ChooserTablePath)
            .Hint("Use FindAssets with ClassFilter=ChooserTable to find valid ChooserTable paths");
    }

#if WITH_EDITORONLY_DATA
    if (!ChooserTable->ResultsStructs.IsValidIndex(RowIndex))
    {
        return UCLI_BOOL_FAIL("Row index %d out of range (total: %d)", RowIndex, ChooserTable->ResultsStructs.Num())
            .Hint("Use ListChooserTableRows to see valid row indices");
    }

    UObject* ResultAsset = LoadObject<UObject>(nullptr, *ResultAssetPath);
    if (!ResultAsset)
    {
        return UCLI_BOOL_FAIL("Could not load result asset %s", *ResultAssetPath)
            .Hint("Use FindAssets to search for valid asset paths");
    }

    FInstancedStruct& ResultStruct = ChooserTable->ResultsStructs[RowIndex];
    ResultStruct.InitializeAs(FAssetChooser::StaticStruct());
    FAssetChooser& AssetChooser = ResultStruct.GetMutable<FAssetChooser>();
    AssetChooser.Asset = ResultAsset;

    ChooserTable->MarkPackageDirty();
    return UCLI_BOOL_OK();
#else
    return UCLI_BOOL_FAIL("SetChooserTableResult requires editor data")
        .Hint("This function is only available in editor builds");
#endif
}

FString UUCLIChooserTableLibrary::ListChooserTableRows(const FString& ChooserTablePath)
{
    UChooserTable* ChooserTable = LoadObject<UChooserTable>(nullptr, *ChooserTablePath);
    if (!ChooserTable)
    {
        return UCLI_FAIL("Could not load ChooserTable %s", *ChooserTablePath)
            .Hint("Use FindAssets with ClassFilter=ChooserTable to find valid ChooserTable paths");
    }

#if WITH_EDITORONLY_DATA
    FString Result;
    for (int32 i = 0; i < ChooserTable->ResultsStructs.Num(); ++i)
    {
        if (!Result.IsEmpty())
        {
            Result += TEXT(",");
        }

        FString AssetPath = TEXT("None");
        const FInstancedStruct& ResultStruct = ChooserTable->ResultsStructs[i];
        if (ResultStruct.IsValid())
        {
            const FAssetChooser* AssetChooser = ResultStruct.GetPtr<FAssetChooser>();
            if (AssetChooser && AssetChooser->Asset)
            {
                AssetPath = AssetChooser->Asset->GetPathName();
            }
        }

        bool bDisabled = ChooserTable->DisabledRows.IsValidIndex(i) ? ChooserTable->DisabledRows[i] : false;
        Result += FString::Printf(TEXT("{\"row\":%d,\"result\":\"%s\",\"disabled\":%s}"),
            i, *AssetPath, bDisabled ? TEXT("true") : TEXT("false"));
    }
    return UCLI_OK(Result);
#else
    return UCLI_FAIL("ListChooserTableRows requires editor data")
        .Hint("This function is only available in editor builds");
#endif
}

bool UUCLIChooserTableLibrary::AddChooserTableColumn(const FString& ChooserTablePath, const FString& ColumnType)
{
    UChooserTable* ChooserTable = LoadObject<UChooserTable>(nullptr, *ChooserTablePath);
    if (!ChooserTable)
    {
        return UCLI_BOOL_FAIL("Could not load ChooserTable %s", *ChooserTablePath)
            .Hint("Use FindAssets with ClassFilter=ChooserTable to find valid ChooserTable paths");
    }

    FInstancedStruct NewColumn;

    if (ColumnType.Equals(TEXT("Bool"), ESearchCase::IgnoreCase))
    {
        NewColumn.InitializeAs(FBoolColumn::StaticStruct());
    }
    else if (ColumnType.Equals(TEXT("Enum"), ESearchCase::IgnoreCase))
    {
        NewColumn.InitializeAs(FEnumColumn::StaticStruct());
    }
    else if (ColumnType.Equals(TEXT("Float"), ESearchCase::IgnoreCase))
    {
        NewColumn.InitializeAs(FFloatRangeColumn::StaticStruct());
    }
    else if (ColumnType.Equals(TEXT("GameplayTag"), ESearchCase::IgnoreCase))
    {
        NewColumn.InitializeAs(FGameplayTagColumn::StaticStruct());
    }
    else if (ColumnType.Equals(TEXT("Object"), ESearchCase::IgnoreCase))
    {
        NewColumn.InitializeAs(FObjectColumn::StaticStruct());
    }
    else if (ColumnType.Equals(TEXT("Randomize"), ESearchCase::IgnoreCase))
    {
        NewColumn.InitializeAs(FRandomizeColumn::StaticStruct());
    }
    else
    {
        return UCLI_BOOL_FAIL("Unknown column type '%s'. Valid types: Bool, Enum, Float, GameplayTag, Object, Randomize", *ColumnType)
            .Hint("Use one of: Bool, Enum, Float, GameplayTag, Object, Randomize");
    }

    ChooserTable->ColumnsStructs.Add(MoveTemp(NewColumn));
    ChooserTable->MarkPackageDirty();
    return UCLI_BOOL_OK();
}
