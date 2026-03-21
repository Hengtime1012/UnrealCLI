#include "Water/UCLIWaterLibrary.h"
#include "Editor.h"
#include "EngineUtils.h"
#include "Subsystems/EditorActorSubsystem.h"
#include "UCLIResponse.h"

static AActor* SpawnWaterBodyByClass(const FString& ClassName, float X, float Y, float Z)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World) return nullptr;
    UClass* WaterClass = FindObject<UClass>(nullptr, *ClassName);
    if (!WaterClass) {
        for (TObjectIterator<UClass> It; It; ++It) {
            if (It->GetName() == ClassName) { WaterClass = *It; break; }
        }
    }
    if (!WaterClass) return nullptr;
    FActorSpawnParameters Params;
    Params.SpawnCollisionHandlingOverride = ESpawnActorCollisionHandlingMethod::AlwaysSpawn;
    AActor* Actor = World->SpawnActor(WaterClass, nullptr, Params);
    if (Actor) Actor->SetActorLocation(FVector(X, Y, Z));
    return Actor;
}

FString UUCLIWaterLibrary::CreateWaterBodyLake(float X, float Y, float Z)
{
    AActor* A = SpawnWaterBodyByClass(TEXT("WaterBodyLake"), X, Y, Z);
    if (!A)
    {
        return UCLI_FAIL("Failed to spawn WaterBodyLake — is the Water plugin enabled?")
            .Hint("Valid water body types: WaterBodyLake, WaterBodyRiver, WaterBodyOcean. Ensure the Water plugin is enabled in the project.");
    }
    return UCLI_OK(A->GetPathName());
}

FString UUCLIWaterLibrary::CreateWaterBodyRiver(float X, float Y, float Z)
{
    AActor* A = SpawnWaterBodyByClass(TEXT("WaterBodyRiver"), X, Y, Z);
    if (!A)
    {
        return UCLI_FAIL("Failed to spawn WaterBodyRiver — is the Water plugin enabled?")
            .Hint("Valid water body types: WaterBodyLake, WaterBodyRiver, WaterBodyOcean. Ensure the Water plugin is enabled in the project.");
    }
    return UCLI_OK(A->GetPathName());
}

FString UUCLIWaterLibrary::CreateWaterBodyOcean(float X, float Y, float Z)
{
    AActor* A = SpawnWaterBodyByClass(TEXT("WaterBodyOcean"), X, Y, Z);
    if (!A)
    {
        return UCLI_FAIL("Failed to spawn WaterBodyOcean — is the Water plugin enabled?")
            .Hint("Valid water body types: WaterBodyLake, WaterBodyRiver, WaterBodyOcean. Ensure the Water plugin is enabled in the project.");
    }
    return UCLI_OK(A->GetPathName());
}

bool UUCLIWaterLibrary::SetWaterMaterial(const FString& ActorPath, const FString& MaterialPath)
{
    return UCLI_BOOL_FAIL("SetWaterMaterial is not yet implemented — use property access via Remote Control instead")
        .Hint("Valid water body types: WaterBodyLake, WaterBodyRiver, WaterBodyOcean. Use setProperty on the water actor to assign materials.");
}

bool UUCLIWaterLibrary::SetWaveSettings(const FString& ActorPath, float Amp, float Len, float Speed)
{
    return UCLI_BOOL_FAIL("SetWaveSettings is not yet implemented")
        .Hint("Valid water body types: WaterBodyLake, WaterBodyRiver, WaterBodyOcean. Use property access via Remote Control to set wave parameters.");
}
