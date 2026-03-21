#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIChooserTableLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIChooserTableLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Creates a Chooser Table asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateChooserTable(const FString& PackagePath, const FString& Name);

    /** Adds a new row to a Chooser Table. Returns the row index. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static int32 AddChooserTableRow(const FString& ChooserTablePath);

    /** Sets the result asset for a row in a Chooser Table. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetChooserTableResult(const FString& ChooserTablePath, int32 RowIndex, const FString& ResultAssetPath);

    /** Lists all rows in a Chooser Table. Returns JSON-formatted info. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListChooserTableRows(const FString& ChooserTablePath);

    /** Adds a column to a Chooser Table. ColumnType: Bool, Enum, Float, GameplayTag, Object, Randomize. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddChooserTableColumn(const FString& ChooserTablePath, const FString& ColumnType);
};
