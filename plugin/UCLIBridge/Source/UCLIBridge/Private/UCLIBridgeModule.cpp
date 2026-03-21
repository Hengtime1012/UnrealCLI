#include "UCLIBridgeModule.h"

#define LOCTEXT_NAMESPACE "FUCLIBridgeModule"

void FUCLIBridgeModule::StartupModule()
{
    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Module started"));
}

void FUCLIBridgeModule::ShutdownModule()
{
    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Module shut down"));
}

#undef LOCTEXT_NAMESPACE

IMPLEMENT_MODULE(FUCLIBridgeModule, UCLIBridge)
