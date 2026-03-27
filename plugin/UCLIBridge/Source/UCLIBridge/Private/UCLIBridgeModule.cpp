#include "UCLIBridgeModule.h"
#include "Misc/CoreMisc.h"

#define LOCTEXT_NAMESPACE "FUCLIBridgeModule"

void FUCLIBridgeModule::StartupModule()
{
    GIsRunningUnattendedScript = true;
    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Module started — dialog suppression enabled (GIsRunningUnattendedScript=true)"));
}

void FUCLIBridgeModule::ShutdownModule()
{
    GIsRunningUnattendedScript = false;
    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Module shut down"));
}

#undef LOCTEXT_NAMESPACE

IMPLEMENT_MODULE(FUCLIBridgeModule, UCLIBridge)
