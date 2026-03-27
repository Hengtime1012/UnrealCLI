#include "UCLITransaction.h"
#include "Editor.h"

FUCLIScopedTransaction::FUCLIScopedTransaction(const FText& Description)
    : TransactionIndex(INDEX_NONE)
    , bCancelled(false)
{
    if (GEditor)
    {
        TransactionIndex = GEditor->BeginTransaction(Description);
    }
}

FUCLIScopedTransaction::~FUCLIScopedTransaction()
{
    if (GEditor && TransactionIndex != INDEX_NONE)
    {
        if (bCancelled)
        {
            GEditor->CancelTransaction(TransactionIndex);
        }
        GEditor->EndTransaction();
    }
}

void FUCLIScopedTransaction::Cancel()
{
    bCancelled = true;
}
