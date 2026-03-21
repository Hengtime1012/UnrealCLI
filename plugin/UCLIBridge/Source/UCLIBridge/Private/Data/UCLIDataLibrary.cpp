#include "Data/UCLIDataLibrary.h"

#include "Engine/DataTable.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Dom/JsonObject.h"
#include "Misc/FileHelper.h"
#include "UCLIResponse.h"

FString UUCLIDataLibrary::CreateDataTable(const FString& PackagePath, const FString& Name, const FString& RowStructPath)
{
    // Find the row struct
    UScriptStruct* RowStruct = FindObject<UScriptStruct>(nullptr, *RowStructPath);
    if (!RowStruct)
    {
        RowStruct = LoadObject<UScriptStruct>(nullptr, *RowStructPath);
    }
    if (!RowStruct)
    {
        return UCLI_FAIL("Could not find row struct %s", *RowStructPath)
            .Hint("Use a full struct path like /Script/Engine.CharacterMovementComponentPostPhysicsTickFunction");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UDataTable* DataTable = NewObject<UDataTable>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!DataTable)
    {
        return UCLI_FAIL("Failed to create DataTable %s", *Name)
            .Hint("Try a different name — the name may conflict with an existing asset");
    }

    DataTable->RowStruct = RowStruct;

    FAssetRegistryModule::AssetCreated(DataTable);
    DataTable->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, DataTable, *PackageFileName, SaveArgs);

    return UCLI_OK(DataTable->GetPathName());
}

bool UUCLIDataLibrary::AddDataTableRow(const FString& DataTablePath, const FString& RowName, const FString& RowDataJson)
{
    UDataTable* DataTable = LoadObject<UDataTable>(nullptr, *DataTablePath);
    if (!DataTable)
    {
        return UCLI_BOOL_FAIL("Could not load DataTable %s", *DataTablePath)
            .Hint("Use FindAssets with ClassFilter=DataTable to find valid DataTable paths");
    }

    if (!DataTable->RowStruct)
    {
        return UCLI_BOOL_FAIL("DataTable %s has no RowStruct", *DataTablePath)
            .Hint("The DataTable was created without a valid row struct — recreate it with a valid RowStructPath");
    }

    // Check if row already exists
    if (DataTable->FindRowUnchecked(FName(*RowName)))
    {
        return UCLI_BOOL_FAIL("Row %s already exists in DataTable %s", *RowName, *DataTablePath)
            .Hint("Use ListDataTableRows to see existing rows, or use a different row name");
    }

    // Parse JSON
    TSharedPtr<FJsonObject> JsonObject;
    TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(RowDataJson);
    if (!FJsonSerializer::Deserialize(Reader, JsonObject) || !JsonObject.IsValid())
    {
        return UCLI_BOOL_FAIL("Failed to parse JSON for row %s", *RowName)
            .Hint("Ensure RowDataJson is valid JSON, e.g. {\"Health\":100,\"Name\":\"Enemy\"}");
    }

    // Allocate a new row
    uint8* RowData = (uint8*)FMemory::Malloc(DataTable->RowStruct->GetStructureSize());
    DataTable->RowStruct->InitializeStruct(RowData);

    // Set property values from JSON
    for (TFieldIterator<FProperty> It(DataTable->RowStruct); It; ++It)
    {
        FProperty* Prop = *It;
        FString PropName = Prop->GetName();

        if (!JsonObject->HasField(PropName))
        {
            continue;
        }

        void* ValuePtr = Prop->ContainerPtrToValuePtr<void>(RowData);

        if (FBoolProperty* BoolProp = CastField<FBoolProperty>(Prop))
        {
            BoolProp->SetPropertyValue(ValuePtr, JsonObject->GetBoolField(PropName));
        }
        else if (FIntProperty* IntProp = CastField<FIntProperty>(Prop))
        {
            IntProp->SetPropertyValue(ValuePtr, (int32)JsonObject->GetIntegerField(PropName));
        }
        else if (FFloatProperty* FloatProp = CastField<FFloatProperty>(Prop))
        {
            FloatProp->SetPropertyValue(ValuePtr, (float)JsonObject->GetNumberField(PropName));
        }
        else if (FDoubleProperty* DoubleProp = CastField<FDoubleProperty>(Prop))
        {
            DoubleProp->SetPropertyValue(ValuePtr, JsonObject->GetNumberField(PropName));
        }
        else if (FStrProperty* StrProp = CastField<FStrProperty>(Prop))
        {
            StrProp->SetPropertyValue(ValuePtr, JsonObject->GetStringField(PropName));
        }
        else if (FNameProperty* NameProp = CastField<FNameProperty>(Prop))
        {
            NameProp->SetPropertyValue(ValuePtr, FName(*JsonObject->GetStringField(PropName)));
        }
        else if (FTextProperty* TextProp = CastField<FTextProperty>(Prop))
        {
            TextProp->SetPropertyValue(ValuePtr, FText::FromString(JsonObject->GetStringField(PropName)));
        }
    }

    DataTable->AddRow(FName(*RowName), *reinterpret_cast<FTableRowBase*>(RowData));

    DataTable->RowStruct->DestroyStruct(RowData);
    FMemory::Free(RowData);

    DataTable->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLIDataLibrary::RemoveDataTableRow(const FString& DataTablePath, const FString& RowName)
{
    UDataTable* DataTable = LoadObject<UDataTable>(nullptr, *DataTablePath);
    if (!DataTable)
    {
        return UCLI_BOOL_FAIL("Could not load DataTable %s", *DataTablePath)
            .Hint("Use FindAssets with ClassFilter=DataTable to find valid DataTable paths");
    }

    if (!DataTable->FindRowUnchecked(FName(*RowName)))
    {
        return UCLI_BOOL_FAIL("Row %s not found in DataTable %s", *RowName, *DataTablePath)
            .Hint("Use ListDataTableRows to see existing rows");
    }

    DataTable->RemoveRow(FName(*RowName));
    DataTable->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLIDataLibrary::ImportDataTableCSV(const FString& DataTablePath, const FString& CSVFilePath)
{
    UDataTable* DataTable = LoadObject<UDataTable>(nullptr, *DataTablePath);
    if (!DataTable)
    {
        return UCLI_BOOL_FAIL("Could not load DataTable %s", *DataTablePath)
            .Hint("Use FindAssets with ClassFilter=DataTable to find valid DataTable paths");
    }

    FString CSVContent;
    if (!FFileHelper::LoadFileToString(CSVContent, *CSVFilePath))
    {
        return UCLI_BOOL_FAIL("Could not read CSV file %s", *CSVFilePath)
            .Hint("Ensure the CSV file path is an absolute disk path and the file exists");
    }

    TArray<FString> Problems = DataTable->CreateTableFromCSVString(CSVContent);

    if (Problems.Num() > 0)
    {
        FString Combined = FString::Join(Problems, TEXT(", "));
        return UCLI_BOOL_FAIL("CSV import errors for %s: %s", *DataTablePath, *Combined)
            .Hint("Ensure the CSV columns match the DataTable row struct fields");
    }

    DataTable->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

FString UUCLIDataLibrary::ListDataTableRows(const FString& DataTablePath)
{
    UDataTable* DataTable = LoadObject<UDataTable>(nullptr, *DataTablePath);
    if (!DataTable)
    {
        return UCLI_FAIL("Could not load DataTable %s", *DataTablePath)
            .Hint("Use FindAssets with ClassFilter=DataTable to find valid DataTable paths");
    }

    TArray<FName> RowNames = DataTable->GetRowNames();
    FString Result;
    for (int32 i = 0; i < RowNames.Num(); ++i)
    {
        if (i > 0) Result += TEXT(",");
        Result += RowNames[i].ToString();
    }

    return UCLI_OK(Result);
}
