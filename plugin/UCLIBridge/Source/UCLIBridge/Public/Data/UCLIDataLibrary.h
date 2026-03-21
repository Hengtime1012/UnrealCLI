#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIDataLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIDataLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a DataTable asset with the specified row struct. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateDataTable(const FString& PackagePath, const FString& Name, const FString& RowStructPath);

    /** Add a row to a DataTable. RowDataJson is a JSON object with field values. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddDataTableRow(const FString& DataTablePath, const FString& RowName, const FString& RowDataJson);

    /** Remove a row from a DataTable by name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveDataTableRow(const FString& DataTablePath, const FString& RowName);

    /** Import CSV data into an existing DataTable. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool ImportDataTableCSV(const FString& DataTablePath, const FString& CSVFilePath);

    /** List all row names in a DataTable, comma-separated. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListDataTableRows(const FString& DataTablePath);
};
