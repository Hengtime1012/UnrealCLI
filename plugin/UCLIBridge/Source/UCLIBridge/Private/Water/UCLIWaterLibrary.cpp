#include "Water/UCLIWaterLibrary.h"
#include "Editor.h"
#include "EngineUtils.h"
#include "Subsystems/EditorActorSubsystem.h"
#include "Components/MeshComponent.h"
#include "UObject/UnrealType.h"
#include "UCLIResponse.h"

static AActor* SpawnWaterBodyByClass(const FString& ClassName, float X, float Y, float Z)
{
    if (!GEditor) return nullptr;

    UClass* WaterClass = FindObject<UClass>(nullptr, *ClassName);
    if (!WaterClass) {
        for (TObjectIterator<UClass> It; It; ++It) {
            if (It->GetName() == ClassName) { WaterClass = *It; break; }
        }
    }
    if (!WaterClass) return nullptr;

    // Validate the class is actually spawnable before attempting
    if (WaterClass->HasAnyClassFlags(CLASS_Abstract | CLASS_Deprecated | CLASS_NewerVersionExists))
    {
        UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: Water class %s is abstract/deprecated, cannot spawn"), *ClassName);
        return nullptr;
    }

    // Use EditorActorSubsystem instead of World->SpawnActor — Water Body actors
    // in UE 5.7 can crash with direct SpawnActor due to internal initialization order
    UEditorActorSubsystem* EditorActorSub = GEditor->GetEditorSubsystem<UEditorActorSubsystem>();
    if (!EditorActorSub) return nullptr;

    AActor* Actor = EditorActorSub->SpawnActorFromClass(WaterClass, FVector(X, Y, Z));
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

static AActor* FindWaterActorByPath(const FString& ActorPath)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World) return nullptr;

    for (TActorIterator<AActor> It(World); It; ++It)
    {
        AActor* Actor = *It;
        if (Actor && (Actor->GetPathName() == ActorPath || Actor->GetActorLabel() == ActorPath || Actor->GetName() == ActorPath))
        {
            return Actor;
        }
    }
    return nullptr;
}

/** Helper: set a float property by partial name match on an object. Returns true if found and set. */
static bool SetFloatPropertyByName(UObject* Obj, const TArray<FString>& NameCandidates, float Value)
{
    for (TFieldIterator<FProperty> PropIt(Obj->GetClass()); PropIt; ++PropIt)
    {
        FProperty* Prop = *PropIt;
        for (const FString& Candidate : NameCandidates)
        {
            if (Prop->GetName().Contains(Candidate))
            {
                if (FFloatProperty* FloatProp = CastField<FFloatProperty>(Prop))
                {
                    FloatProp->SetPropertyValue_InContainer(Obj, Value);
                    return true;
                }
                else if (FDoubleProperty* DoubleProp = CastField<FDoubleProperty>(Prop))
                {
                    DoubleProp->SetPropertyValue_InContainer(Obj, (double)Value);
                    return true;
                }
            }
        }
    }
    return false;
}

bool UUCLIWaterLibrary::SetWaterMaterial(const FString& ActorPath, const FString& MaterialPath)
{
    AActor* Actor = FindWaterActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find water actor: %s", *ActorPath)
            .Hint("Use GetAllLevelActors or FindAssets to find valid actor paths. Actor can be matched by path, label, or name.");
    }

    UMaterialInterface* Mat = LoadObject<UMaterialInterface>(nullptr, *MaterialPath);
    if (!Mat)
    {
        return UCLI_BOOL_FAIL("Could not load material: %s", *MaterialPath)
            .Hint("Use FindAssets with ClassFilter=Material or ClassFilter=MaterialInstance to find valid material paths.");
    }

    // Search for a mesh component on the water actor that we can assign a material to
    TArray<UActorComponent*> Components;
    Actor->GetComponents(Components);

    UMeshComponent* WaterMeshComp = nullptr;
    for (UActorComponent* Comp : Components)
    {
        if (!Comp) continue;
        // Prefer components with "Water" or "Mesh" in the name
        if (Comp->GetName().Contains(TEXT("Water")) || Comp->GetName().Contains(TEXT("Mesh")))
        {
            if (UMeshComponent* MC = Cast<UMeshComponent>(Comp))
            {
                WaterMeshComp = MC;
                break;
            }
        }
    }

    // Fallback: use any mesh component
    if (!WaterMeshComp)
    {
        for (UActorComponent* Comp : Components)
        {
            if (UMeshComponent* MC = Cast<UMeshComponent>(Comp))
            {
                WaterMeshComp = MC;
                break;
            }
        }
    }

    if (WaterMeshComp)
    {
        WaterMeshComp->SetMaterial(0, Mat);
        Actor->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    // No mesh component found — try reflection on the actor for material override properties
    for (TFieldIterator<FProperty> PropIt(Actor->GetClass()); PropIt; ++PropIt)
    {
        FProperty* Prop = *PropIt;
        if (Prop->GetName().Contains(TEXT("Material")) || Prop->GetName().Contains(TEXT("WaterMaterial")))
        {
            if (FObjectProperty* ObjProp = CastField<FObjectProperty>(Prop))
            {
                if (ObjProp->PropertyClass && Mat->IsA(ObjProp->PropertyClass))
                {
                    ObjProp->SetObjectPropertyValue_InContainer(Actor, Mat);
                    Actor->MarkPackageDirty();
                    return UCLI_BOOL_OK();
                }
            }
        }
    }

    // Also check components for material properties via reflection
    for (UActorComponent* Comp : Components)
    {
        if (!Comp) continue;
        for (TFieldIterator<FProperty> PropIt(Comp->GetClass()); PropIt; ++PropIt)
        {
            FProperty* Prop = *PropIt;
            if (Prop->GetName().Contains(TEXT("Material")) || Prop->GetName().Contains(TEXT("WaterMaterial")))
            {
                if (FObjectProperty* ObjProp = CastField<FObjectProperty>(Prop))
                {
                    if (ObjProp->PropertyClass && Mat->IsA(ObjProp->PropertyClass))
                    {
                        ObjProp->SetObjectPropertyValue_InContainer(Comp, Mat);
                        Actor->MarkPackageDirty();
                        return UCLI_BOOL_OK();
                    }
                }
            }
        }
    }

    return UCLI_BOOL_FAIL("Found water actor but could not find a mesh component or material property to set on: %s", *ActorPath)
        .Hint("Use unreal_write_property to set the material directly. Use unreal_discover with describeProperties on the actor to find the correct property name.");
}

bool UUCLIWaterLibrary::SetWaveSettings(const FString& ActorPath, float Amp, float Len, float Speed)
{
    AActor* Actor = FindWaterActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find water actor: %s", *ActorPath)
            .Hint("Use GetAllLevelActors or FindAssets to find valid actor paths. Actor can be matched by path, label, or name.");
    }

    int32 PropsSet = 0;
    TArray<FString> AllPropNames;

    // Try setting wave properties on the actor itself
    TArray<FString> AmpNames = { TEXT("WaveAmplitude"), TEXT("MaxWaveHeight"), TEXT("MaxWaveHeightOffset") };
    TArray<FString> LenNames = { TEXT("WaveLength"), TEXT("WavelengthBase"), TEXT("Wavelength") };
    TArray<FString> SpeedNames = { TEXT("WaveSpeed"), TEXT("WaveSpeedBase") };

    if (SetFloatPropertyByName(Actor, AmpNames, Amp)) PropsSet++;
    if (SetFloatPropertyByName(Actor, LenNames, Len)) PropsSet++;
    if (SetFloatPropertyByName(Actor, SpeedNames, Speed)) PropsSet++;

    // If not all found on the actor, check components
    if (PropsSet < 3)
    {
        TArray<UActorComponent*> Components;
        Actor->GetComponents(Components);

        for (UActorComponent* Comp : Components)
        {
            if (!Comp) continue;
            if (PropsSet >= 3) break;

            if (SetFloatPropertyByName(Comp, AmpNames, Amp)) PropsSet++;
            if (SetFloatPropertyByName(Comp, LenNames, Len)) PropsSet++;
            if (SetFloatPropertyByName(Comp, SpeedNames, Speed)) PropsSet++;
        }
    }

    if (PropsSet > 0)
    {
        Actor->MarkPackageDirty();

        // Collect all property names for diagnostic info
        for (TFieldIterator<FProperty> PropIt(Actor->GetClass()); PropIt; ++PropIt)
        {
            if (PropIt->GetName().Contains(TEXT("Wave")) || PropIt->GetName().Contains(TEXT("wave")))
            {
                AllPropNames.Add(PropIt->GetName());
            }
        }

        if (PropsSet < 3)
        {
            UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: SetWaveSettings only matched %d of 3 wave properties on %s. Available wave props: %s"),
                PropsSet, *ActorPath, *FString::Join(AllPropNames, TEXT(", ")));
        }

        return UCLI_BOOL_OK();
    }

    // Collect all property names for the hint
    for (TFieldIterator<FProperty> PropIt(Actor->GetClass()); PropIt; ++PropIt)
    {
        AllPropNames.Add(PropIt->GetName());
    }

    return UCLI_BOOL_FAIL("No wave properties found on water actor: %s. The actor class %s may not expose wave settings as direct float properties.", *ActorPath, *Actor->GetClass()->GetName())
        .Hint("Use unreal_discover with describeProperties=true on the actor to inspect available properties. Then use unreal_write_property to set wave parameters directly.");
}
