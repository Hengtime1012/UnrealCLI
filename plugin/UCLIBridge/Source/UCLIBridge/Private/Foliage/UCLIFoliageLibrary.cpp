#include "Foliage/UCLIFoliageLibrary.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "UCLIResponse.h"
#include "Editor.h"
#include "EngineUtils.h"
#include "FoliageType.h"
#include "InstancedFoliageActor.h"

FString UUCLIFoliageLibrary::CreateFoliageType(const FString& PackagePath, const FString& Name, const FString& StaticMeshPath)
{
    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();
    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* Factory = nullptr;
    for (UFactory* F : Factories)
    {
        if (F && F->GetSupportedClass() && F->GetSupportedClass()->GetName().Contains(TEXT("FoliageType")))
        { Factory = F; break; }
    }
    if (!Factory)
    {
        return UCLI_FAIL("No FoliageType factory found")
            .Hint("Ensure the Foliage plugin is enabled in the project");
    }
    UObject* Asset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), nullptr, Factory);
    if (!Asset)
    {
        return UCLI_FAIL("Failed to create FoliageType %s at %s", *Name, *PackagePath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }
    return UCLI_OK(Asset->GetPathName());
}

// ── Helpers ─────────────────────────────────────────────────────────

static UWorld* GetEditorWorld()
{
    if (!GEditor) return nullptr;
    return GEditor->GetEditorWorldContext().World();
}

static AInstancedFoliageActor* FindOrCreateFoliageActor(UWorld* World)
{
    if (!World) return nullptr;
    return AInstancedFoliageActor::GetInstancedFoliageActorForCurrentLevel(World);
}

// ── PaintFoliageAtLocation ──────────────────────────────────────────

bool UUCLIFoliageLibrary::PaintFoliageAtLocation(const FString& FoliageTypePath, float X, float Y, float Z, int32 Count)
{
    if (Count <= 0)
    {
        return UCLI_BOOL_FAIL("Count must be greater than 0")
            .Hint("Provide a positive integer for the number of instances to paint");
    }

    UFoliageType* FoliageType = LoadObject<UFoliageType>(nullptr, *UCLISanitizePath(FoliageTypePath));
    if (!FoliageType)
    {
        return UCLI_BOOL_FAIL("Could not load FoliageType at %s", *FoliageTypePath)
            .Hint("Use FindAssets with ClassFilter=FoliageType to find valid foliage type paths");
    }

    UWorld* World = GetEditorWorld();
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Ensure a level is open in the editor");
    }

    AInstancedFoliageActor* IFA = FindOrCreateFoliageActor(World);
    if (!IFA)
    {
        return UCLI_BOOL_FAIL("Could not get or create InstancedFoliageActor for the current level")
            .Hint("Ensure a level is loaded and editable");
    }

    FFoliageInfo* Info = IFA->FindOrAddMesh(FoliageType);
    if (!Info)
    {
        return UCLI_BOOL_FAIL("Could not find or create foliage mesh info for type %s", *FoliageTypePath)
            .Hint("The foliage type may be invalid or incompatible");
    }

    // Scatter instances in a small radius around the target location
    TArray<FFoliageInstance> Instances;
    Instances.Reserve(Count);
    for (int32 i = 0; i < Count; i++)
    {
        FFoliageInstance Instance;
        Instance.Location = FVector(
            X + FMath::RandRange(-50.f, 50.f),
            Y + FMath::RandRange(-50.f, 50.f),
            Z
        );
        Instance.Rotation = FRotator(0.f, FMath::RandRange(0.f, 360.f), 0.f);
        Instance.DrawScale3D = FVector3f(1.f);
        Instances.Add(Instance);
    }

    TArray<const FFoliageInstance*> InstancePtrs;
    InstancePtrs.Reserve(Instances.Num());
    for (const FFoliageInstance& Inst : Instances)
    {
        InstancePtrs.Add(&Inst);
    }
    Info->AddInstances(FoliageType, InstancePtrs);
    IFA->MarkPackageDirty();

    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Painted %d foliage instances of %s at (%.0f, %.0f, %.0f)"),
        Count, *FoliageTypePath, X, Y, Z);

    return UCLI_BOOL_OK();
}

// ── RemoveFoliageInRadius ───────────────────────────────────────────

bool UUCLIFoliageLibrary::RemoveFoliageInRadius(float X, float Y, float Z, float Radius)
{
    if (Radius <= 0.f)
    {
        return UCLI_BOOL_FAIL("Radius must be greater than 0")
            .Hint("Provide a positive radius in world units (centimeters)");
    }

    UWorld* World = GetEditorWorld();
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Ensure a level is open in the editor");
    }

    const FVector Center(X, Y, Z);
    const float RadiusSq = Radius * Radius;
    int32 TotalRemoved = 0;

    for (TActorIterator<AInstancedFoliageActor> ActorIt(World); ActorIt; ++ActorIt)
    {
        AInstancedFoliageActor* IFA = *ActorIt;
        if (!IFA) continue;

        const TMap<UFoliageType*, TUniqueObj<FFoliageInfo>>& FoliageMeshes = IFA->GetFoliageInfos();

        // Iterate the const foliage infos to find instances within radius,
        // then use FindOrAddMesh (mutable) for removal
        TArray<TPair<UFoliageType*, TArray<int32>>> RemovalList;
        for (const auto& Pair : FoliageMeshes)
        {
            const FFoliageInfo& Info = *Pair.Value;
            TArray<int32> IndicesToRemove;

            for (int32 i = 0; i < Info.Instances.Num(); i++)
            {
                if (FVector::DistSquared(Info.Instances[i].Location, Center) <= RadiusSq)
                {
                    IndicesToRemove.Add(i);
                }
            }

            if (IndicesToRemove.Num() > 0)
            {
                RemovalList.Add(TPair<UFoliageType*, TArray<int32>>(Pair.Key, MoveTemp(IndicesToRemove)));
            }
        }

        for (auto& RemovalEntry : RemovalList)
        {
            FFoliageInfo* MutableInfo = IFA->FindOrAddMesh(RemovalEntry.Key);
            if (!MutableInfo) continue;
            MutableInfo->RemoveInstances(RemovalEntry.Value, true);
            TotalRemoved += RemovalEntry.Value.Num();
        }

        if (TotalRemoved > 0)
        {
            IFA->MarkPackageDirty();
        }
    }

    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Removed %d foliage instances within radius %.0f of (%.0f, %.0f, %.0f)"),
        TotalRemoved, Radius, X, Y, Z);

    return UCLI_BOOL_OK();
}

// ── SetFoliageDensity ───────────────────────────────────────────────

bool UUCLIFoliageLibrary::SetFoliageDensity(const FString& FoliageTypePath, float Density)
{
    UFoliageType* FoliageType = LoadObject<UFoliageType>(nullptr, *UCLISanitizePath(FoliageTypePath));
    if (!FoliageType)
    {
        return UCLI_BOOL_FAIL("Could not load FoliageType at %s", *FoliageTypePath)
            .Hint("Use FindAssets with ClassFilter=FoliageType to find valid foliage type paths");
    }

    if (Density < 0.f)
    {
        return UCLI_BOOL_FAIL("Density must be >= 0, got %f", Density)
            .Hint("Density is a scaling factor: 0 = no foliage, 1 = normal density, >1 = denser");
    }

    FoliageType->Density = Density;
    FoliageType->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

// ── ListFoliageTypes ────────────────────────────────────────────────

FString UUCLIFoliageLibrary::ListFoliageTypes()
{
    IAssetRegistry& AssetRegistry = FModuleManager::LoadModuleChecked<FAssetRegistryModule>("AssetRegistry").Get();

    FARFilter Filter;
    Filter.ClassPaths.Add(FTopLevelAssetPath(TEXT("/Script/Foliage"), TEXT("FoliageType_InstancedStaticMesh")));
    Filter.ClassPaths.Add(FTopLevelAssetPath(TEXT("/Script/Foliage"), TEXT("FoliageType")));
    Filter.bRecursiveClasses = true;

    TArray<FAssetData> Assets;
    AssetRegistry.GetAssets(Filter, Assets);

    if (Assets.Num() == 0)
    {
        return UCLI_OK(TEXT(""));
    }

    FString Result;
    for (int32 i = 0; i < Assets.Num(); i++)
    {
        if (i > 0) Result += TEXT(",");
        Result += Assets[i].GetObjectPathString();
    }

    return UCLI_OK(Result);
}

// ── GetFoliageCountInRadius ─────────────────────────────────────────

int32 UUCLIFoliageLibrary::GetFoliageCountInRadius(float X, float Y, float Z, float Radius)
{
    UWorld* World = GetEditorWorld();
    if (!World)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: GetFoliageCountInRadius - No editor world available"));
        return 0;
    }

    if (Radius <= 0.f)
    {
        UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: GetFoliageCountInRadius - Radius must be > 0"));
        return 0;
    }

    const FVector Center(X, Y, Z);
    const float RadiusSq = Radius * Radius;
    int32 Count = 0;

    for (TActorIterator<AInstancedFoliageActor> ActorIt(World); ActorIt; ++ActorIt)
    {
        AInstancedFoliageActor* IFA = *ActorIt;
        if (!IFA) continue;

        const TMap<UFoliageType*, TUniqueObj<FFoliageInfo>>& FoliageMeshes = IFA->GetFoliageInfos();
        for (const auto& Pair : FoliageMeshes)
        {
            const FFoliageInfo& Info = *Pair.Value;
            for (const FFoliageInstance& Instance : Info.Instances)
            {
                if (FVector::DistSquared(Instance.Location, Center) <= RadiusSq)
                {
                    Count++;
                }
            }
        }
    }

    return Count;
}
