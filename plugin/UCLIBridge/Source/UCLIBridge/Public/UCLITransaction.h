#pragma once

#include "CoreMinimal.h"

/**
 * RAII wrapper around GEditor->BeginTransaction / EndTransaction.
 * Provides undo support for bridge operations.
 */
class FUCLIScopedTransaction
{
public:
    explicit FUCLIScopedTransaction(const FText& Description);
    ~FUCLIScopedTransaction();

    /** Cancel the transaction — undoes all changes made since construction. */
    void Cancel();

    /** Check if this transaction was cancelled. */
    bool IsCancelled() const { return bCancelled; }

private:
    int32 TransactionIndex;
    bool bCancelled;
};
