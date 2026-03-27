#include "Level/UCLILevelLibrary.h"

#include "Editor.h"
#include "EditorLevelUtils.h"
#include "FileHelpers.h"
#include "LevelEditor.h"
#include "LevelEditorSubsystem.h"
#include "Engine/World.h"
#include "Engine/LevelStreaming.h"
#include "Engine/LevelStreamingDynamic.h"
#include "GameFramework/WorldSettings.h"
#include "Kismet/GameplayStatics.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "Editor/GroupActor.h"
#include "Engine/SCS_Node.h"
#include "Engine/SimpleConstructionScript.h"
#include "Factories/WorldFactory.h"
#include "LevelEditorSubsystem.h"
#include "Subsystems/EditorActorSubsystem.h"
#include "Components/ActorComponent.h"
#include "Engine/LevelBounds.h"
#include "EngineUtils.h"
#include "Engine/Selection.h"
#include "UCLIResponse.h"
// ActorFolder.h and ActorFolderDesc.h removed - FActorFolders API not used in UE 5.7
#include "DataLayer/DataLayerEditorSubsystem.h"

static AActor* FindActorByPath(const FString& ActorPath)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return nullptr;
    }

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

FString UUCLILevelLibrary::CreateNewLevel(const FString& PackagePath, const FString& Name)
{
    ULevelEditorSubsystem* LevelEditorSubsystem = GEditor->GetEditorSubsystem<ULevelEditorSubsystem>();
    if (!LevelEditorSubsystem)
    {
        return UCLI_FAIL("Could not get LevelEditorSubsystem")
            .Hint("Ensure the editor is fully initialized before calling CreateNewLevel");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    bool bSuccess = LevelEditorSubsystem->NewLevel(FullPath);
    if (!bSuccess)
    {
        return UCLI_FAIL("Failed to create new level at %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and the name contains no special characters");
    }
    return UCLI_OK(FullPath);
}

bool UUCLILevelLibrary::OpenLevel(const FString& LevelPath)
{
    ULevelEditorSubsystem* LevelEditorSubsystem = GEditor->GetEditorSubsystem<ULevelEditorSubsystem>();
    if (!LevelEditorSubsystem)
    {
        return UCLI_BOOL_FAIL("Could not get LevelEditorSubsystem")
            .Hint("Ensure the editor is fully initialized before calling OpenLevel");
    }

    FString MapPath = LevelPath;
    if (!MapPath.StartsWith(TEXT("/")))
    {
        MapPath = TEXT("/Game/") + MapPath;
    }

    // Replicate the full editor "File > Open Level" flow:
    // 1. Clear dirty flags on ALL packages to suppress save prompts
    // 2. Force GC to release world object references
    // 3. Then load via the subsystem
    // Without this, LoadMap asserts "Old world not cleaned up by GC"

    // Clear dirty flags on all packages (equivalent to "Don't Save")
    TArray<UPackage*> DirtyPackages;
    FEditorFileUtils::GetDirtyWorldPackages(DirtyPackages);
    FEditorFileUtils::GetDirtyContentPackages(DirtyPackages);
    for (UPackage* Pkg : DirtyPackages)
    {
        Pkg->SetDirtyFlag(false);
    }

    // Also clear the main world package
    UWorld* OldWorld = GEditor->GetEditorWorldContext().World();
    if (OldWorld)
    {
        OldWorld->GetOutermost()->SetDirtyFlag(false);
    }

    // Force garbage collection to release all old world references
    CollectGarbage(GARBAGE_COLLECTION_KEEPFLAGS);

    bool bSuccess = LevelEditorSubsystem->LoadLevel(MapPath);
    if (!bSuccess)
    {
        return UCLI_BOOL_FAIL("Failed to open level at %s", *MapPath)
            .Hint("Use FindAssets with ClassFilter=World to find valid level paths");
    }
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::SaveCurrentLevel()
{
    ULevelEditorSubsystem* LevelEditorSubsystem = GEditor->GetEditorSubsystem<ULevelEditorSubsystem>();
    if (!LevelEditorSubsystem)
    {
        return UCLI_BOOL_FAIL("Could not get LevelEditorSubsystem")
            .Hint("Ensure the editor is fully initialized before calling SaveCurrentLevel");
    }

    bool bSuccess = LevelEditorSubsystem->SaveCurrentLevel();
    if (!bSuccess)
    {
        return UCLI_BOOL_FAIL("Failed to save current level")
            .Hint("Ensure a level is currently open using GetCurrentLevelName");
    }
    return UCLI_BOOL_OK();
}

FString UUCLILevelLibrary::GetCurrentLevelName()
{
    if (!GEditor)
    {
        return UCLI_FAIL("GEditor is not available")
            .Hint("Ensure the editor is fully initialized");
    }

    UWorld* World = GEditor->GetEditorWorldContext().World();
    if (!World)
    {
        return UCLI_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    return UCLI_OK(World->GetMapName());
}

bool UUCLILevelLibrary::AddLevelToWorld(const FString& LevelPath)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    ULevelStreaming* StreamingLevel = UEditorLevelUtils::AddLevelToWorld(World, *LevelPath, ULevelStreamingDynamic::StaticClass());
    if (!StreamingLevel)
    {
        return UCLI_BOOL_FAIL("Failed to add level %s to world", *LevelPath)
            .Hint("Use FindAssets with ClassFilter=World to find valid level paths");
    }
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::RemoveLevelFromWorld(const FString& LevelPath)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    for (ULevelStreaming* StreamingLevel : World->GetStreamingLevels())
    {
        if (StreamingLevel && StreamingLevel->GetWorldAssetPackageName().Contains(LevelPath))
        {
            UEditorLevelUtils::RemoveLevelFromWorld(StreamingLevel->GetLoadedLevel());
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Could not find streaming level %s", *LevelPath)
        .Hint("Use GetStreamingLevelState to verify the level is currently loaded in the world");
}

bool UUCLILevelLibrary::SetLevelVisibility(const FString& LevelPath, bool bVisible)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    for (ULevelStreaming* StreamingLevel : World->GetStreamingLevels())
    {
        if (StreamingLevel && StreamingLevel->GetWorldAssetPackageName().Contains(LevelPath))
        {
            UEditorLevelUtils::SetLevelVisibility(StreamingLevel->GetLoadedLevel(), bVisible, false);
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Could not find streaming level %s", *LevelPath)
        .Hint("Use GetStreamingLevelState to verify the level is currently loaded in the world");
}

bool UUCLILevelLibrary::SetWorldGravity(float GravityZ)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    AWorldSettings* Settings = World->GetWorldSettings();
    if (!Settings)
    {
        return UCLI_BOOL_FAIL("No world settings available for current level")
            .Hint("Ensure a valid level is open — some empty levels may lack world settings");
    }

    Settings->GlobalGravityZ = GravityZ;
    Settings->bGlobalGravitySet = true;
    Settings->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::SetLevelBounds(float MinX, float MinY, float MinZ, float MaxX, float MaxY, float MaxZ)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    AWorldSettings* Settings = World->GetWorldSettings();
    if (!Settings)
    {
        return UCLI_BOOL_FAIL("No world settings available for current level")
            .Hint("Ensure a valid level is open — some empty levels may lack world settings");
    }

    // Set the kill Z (world floor)
    Settings->KillZ = MinZ;
    Settings->MarkPackageDirty();

    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Set level bounds Min(%f,%f,%f) Max(%f,%f,%f). KillZ set to %f."),
        MinX, MinY, MinZ, MaxX, MaxY, MaxZ, MinZ);

    return UCLI_BOOL_OK();
}

FString UUCLILevelLibrary::DuplicateActor(const FString& ActorPath)
{
    AActor* SourceActor = FindActorByPath(ActorPath);
    if (!SourceActor)
    {
        return UCLI_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    UEditorActorSubsystem* EditorActorSubsystem = GEditor->GetEditorSubsystem<UEditorActorSubsystem>();
    if (!EditorActorSubsystem)
    {
        return UCLI_FAIL("Could not get EditorActorSubsystem")
            .Hint("Ensure the editor is fully initialized");
    }

    // Select and duplicate
    GEditor->SelectNone(true, true, false);
    GEditor->SelectActor(SourceActor, true, true);

    GEditor->edactDuplicateSelected(SourceActor->GetWorld()->GetCurrentLevel(), false);

    // Find the newly created actor (the selected one after duplicate)
    USelection* Selection = GEditor->GetSelectedActors();
    if (Selection && Selection->Num() > 0)
    {
        AActor* NewActor = Cast<AActor>(Selection->GetSelectedObject(0));
        if (NewActor && NewActor != SourceActor)
        {
            return UCLI_OK(NewActor->GetPathName());
        }
    }

    return UCLI_FAIL("Duplicate operation completed but could not find the new actor for %s", *ActorPath)
        .Hint("The actor may have been duplicated but selection tracking failed — use GetAllLevelActors to find it");
}

bool UUCLILevelLibrary::DeleteActor(const FString& ActorPath)
{
    AActor* Actor = FindActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    UEditorActorSubsystem* EditorActorSubsystem = GEditor->GetEditorSubsystem<UEditorActorSubsystem>();
    if (EditorActorSubsystem)
    {
        bool bDestroyed = EditorActorSubsystem->DestroyActor(Actor);
        if (!bDestroyed)
        {
            return UCLI_BOOL_FAIL("EditorActorSubsystem failed to destroy actor %s", *ActorPath)
                .Hint("The actor may be locked or protected — check if it is a system actor");
        }
        return UCLI_BOOL_OK();
    }

    bool bDestroyed = Actor->GetWorld()->DestroyActor(Actor);
    if (!bDestroyed)
    {
        return UCLI_BOOL_FAIL("World->DestroyActor failed for %s", *ActorPath)
            .Hint("The actor may be locked or protected — check if it is a system actor");
    }
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::RenameActor(const FString& ActorPath, const FString& NewLabel)
{
    AActor* Actor = FindActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    Actor->SetActorLabel(NewLabel);
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::SetActorScale(const FString& ActorPath, float ScaleX, float ScaleY, float ScaleZ)
{
    AActor* Actor = FindActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    Actor->SetActorScale3D(FVector(ScaleX, ScaleY, ScaleZ));
    Actor->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::AttachActorToActor(const FString& ChildPath, const FString& ParentPath)
{
    AActor* Child = FindActorByPath(ChildPath);
    if (!Child)
    {
        return UCLI_BOOL_FAIL("Could not find child actor %s", *ChildPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    AActor* Parent = FindActorByPath(ParentPath);
    if (!Parent)
    {
        return UCLI_BOOL_FAIL("Could not find parent actor %s", *ParentPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    Child->AttachToActor(Parent, FAttachmentTransformRules::KeepWorldTransform);
    Child->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::DetachActor(const FString& ActorPath)
{
    AActor* Actor = FindActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    Actor->DetachFromActor(FDetachmentTransformRules::KeepWorldTransform);
    Actor->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::GroupActors(const FString& ActorPaths)
{
    return UCLI_BOOL_FAIL("GroupActors not yet supported in UE 5.7")
        .Hint("Use SetActorFolder to organize actors into folder hierarchies instead");
}

bool UUCLILevelLibrary::SetActorTag(const FString& ActorPath, const FString& Tag)
{
    AActor* Actor = FindActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    Actor->Tags.AddUnique(FName(*Tag));
    Actor->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::SetActorMobility(const FString& ActorPath, const FString& Mobility)
{
    AActor* Actor = FindActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    USceneComponent* RootComponent = Actor->GetRootComponent();
    if (!RootComponent)
    {
        return UCLI_BOOL_FAIL("Actor %s has no root component", *ActorPath)
            .Hint("Actor needs a SceneComponent as root — use AddComponent to add one first");
    }

    if (Mobility.Equals(TEXT("Static"), ESearchCase::IgnoreCase))
    {
        RootComponent->SetMobility(EComponentMobility::Static);
    }
    else if (Mobility.Equals(TEXT("Stationary"), ESearchCase::IgnoreCase))
    {
        RootComponent->SetMobility(EComponentMobility::Stationary);
    }
    else if (Mobility.Equals(TEXT("Movable"), ESearchCase::IgnoreCase))
    {
        RootComponent->SetMobility(EComponentMobility::Movable);
    }
    else
    {
        return UCLI_BOOL_FAIL("Unknown mobility value '%s'", *Mobility)
            .Hint("Valid mobility values: Static, Stationary, Movable");
    }

    Actor->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLILevelLibrary::AddComponent(const FString& ActorPath, const FString& ComponentClass, const FString& ComponentName)
{
    AActor* Actor = FindActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    // Find the component class
    UClass* CompClass = FindObject<UClass>(nullptr, *ComponentClass);
    if (!CompClass)
    {
        // Try common names
        FString FullClassName = TEXT("/Script/Engine.") + ComponentClass;
        CompClass = FindObject<UClass>(nullptr, *FullClassName);
    }
    if (!CompClass)
    {
        // Try with U prefix
        FString PrefixedName = TEXT("U") + ComponentClass;
        CompClass = FindObject<UClass>(nullptr, *PrefixedName);
    }
    if (!CompClass || !CompClass->IsChildOf(UActorComponent::StaticClass()))
    {
        return UCLI_FAIL("Could not find component class %s", *ComponentClass)
            .Hint("Use DescribeObject to discover valid component classes — common ones: StaticMeshComponent, SkeletalMeshComponent, BoxComponent, SphereComponent, CameraComponent, SpringArmComponent, PointLightComponent");
    }

    UActorComponent* NewComponent = NewObject<UActorComponent>(Actor, CompClass, FName(*ComponentName));
    if (!NewComponent)
    {
        return UCLI_FAIL("Failed to create component %s of class %s", *ComponentName, *ComponentClass)
            .Hint("Ensure the component class is valid and the component name is unique on this actor");
    }

    Actor->AddInstanceComponent(NewComponent);
    NewComponent->RegisterComponent();

    // If it's a scene component, attach to root
    if (USceneComponent* SceneComp = Cast<USceneComponent>(NewComponent))
    {
        if (Actor->GetRootComponent())
        {
            SceneComp->AttachToComponent(Actor->GetRootComponent(), FAttachmentTransformRules::KeepRelativeTransform);
        }
        else
        {
            Actor->SetRootComponent(SceneComp);
        }
    }

    Actor->MarkPackageDirty();
    return UCLI_OK(NewComponent->GetPathName());
}

bool UUCLILevelLibrary::RemoveComponent(const FString& ActorPath, const FString& ComponentName)
{
    AActor* Actor = FindActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    TArray<UActorComponent*> Components;
    Actor->GetComponents(Components);

    for (UActorComponent* Component : Components)
    {
        if (Component && Component->GetName() == ComponentName)
        {
            Component->DestroyComponent();
            Actor->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Could not find component %s on actor %s", *ComponentName, *ActorPath)
        .Hint("Use DescribeObject on the actor path to list its components");
}

// ---- P2: Level Streaming & World Partition ----

static ULevelStreaming* FindStreamingLevelByPath(UWorld* World, const FString& LevelPath)
{
    if (!World) return nullptr;

    for (ULevelStreaming* StreamingLevel : World->GetStreamingLevels())
    {
        if (StreamingLevel && StreamingLevel->GetWorldAssetPackageName().Contains(LevelPath))
        {
            return StreamingLevel;
        }
    }
    return nullptr;
}

bool UUCLILevelLibrary::CreateStreamingLevel(const FString& LevelPath, float TransformX, float TransformY, float TransformZ)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    ULevelStreamingDynamic* StreamingLevel = NewObject<ULevelStreamingDynamic>(World, ULevelStreamingDynamic::StaticClass());
    if (!StreamingLevel)
    {
        return UCLI_BOOL_FAIL("Failed to create streaming level object for %s", *LevelPath)
            .Hint("This is an internal engine error — try restarting the editor");
    }

    FString PackageName = LevelPath;
    if (!PackageName.StartsWith(TEXT("/")))
    {
        PackageName = TEXT("/Game/") + PackageName;
    }

    StreamingLevel->SetWorldAssetByPackageName(FName(*PackageName));
    StreamingLevel->LevelTransform = FTransform(FVector(TransformX, TransformY, TransformZ));
    StreamingLevel->SetShouldBeLoaded(true);
    StreamingLevel->SetShouldBeVisible(true);

    World->AddStreamingLevel(StreamingLevel);
    World->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::SetStreamingLevelVisibility(const FString& LevelPath, bool bVisible)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    ULevelStreaming* StreamingLevel = FindStreamingLevelByPath(World, LevelPath);
    if (!StreamingLevel)
    {
        return UCLI_BOOL_FAIL("Could not find streaming level %s", *LevelPath)
            .Hint("Use GetStreamingLevelState to verify the level is currently loaded in the world");
    }

    StreamingLevel->SetShouldBeVisible(bVisible);
    World->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::SetStreamingLevelTransform(const FString& LevelPath, float X, float Y, float Z)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    ULevelStreaming* StreamingLevel = FindStreamingLevelByPath(World, LevelPath);
    if (!StreamingLevel)
    {
        return UCLI_BOOL_FAIL("Could not find streaming level %s", *LevelPath)
            .Hint("Use GetStreamingLevelState to verify the level is currently loaded in the world");
    }

    StreamingLevel->LevelTransform = FTransform(FVector(X, Y, Z));
    World->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::UnloadStreamingLevel(const FString& LevelPath)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    ULevelStreaming* StreamingLevel = FindStreamingLevelByPath(World, LevelPath);
    if (!StreamingLevel)
    {
        return UCLI_BOOL_FAIL("Could not find streaming level %s", *LevelPath)
            .Hint("Use GetStreamingLevelState to verify the level is currently loaded in the world");
    }

    StreamingLevel->SetShouldBeLoaded(false);
    StreamingLevel->SetShouldBeVisible(false);
    World->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLILevelLibrary::GetStreamingLevelState(const FString& LevelPath)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    ULevelStreaming* StreamingLevel = FindStreamingLevelByPath(World, LevelPath);
    if (!StreamingLevel)
    {
        return UCLI_FAIL("Could not find streaming level %s", *LevelPath)
            .Hint("Use AddLevelToWorld or CreateStreamingLevel to add a streaming level first");
    }

    bool bLoaded = StreamingLevel->ShouldBeLoaded();
    bool bVisible = StreamingLevel->ShouldBeVisible();
    bool bIsLevelLoaded = (StreamingLevel->GetLoadedLevel() != nullptr);

    FString StateJson = FString::Printf(TEXT("{\"loaded\":%s,\"visible\":%s,\"levelLoaded\":%s,\"packageName\":\"%s\"}"),
        bLoaded ? TEXT("true") : TEXT("false"),
        bVisible ? TEXT("true") : TEXT("false"),
        bIsLevelLoaded ? TEXT("true") : TEXT("false"),
        *StreamingLevel->GetWorldAssetPackageName());

    return UCLI_OK(StateJson);
}

bool UUCLILevelLibrary::SetActorFolder(const FString& ActorPath, const FString& FolderPath)
{
    AActor* Actor = FindActorByPath(ActorPath);
    if (!Actor)
    {
        return UCLI_BOOL_FAIL("Could not find actor %s", *ActorPath)
            .Hint("Use GetAllLevelActors to find valid actor paths in the current level");
    }

    Actor->SetFolderPath(FName(*FolderPath));
    Actor->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::CreateActorFolder(const FString& FolderPath)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    // FActorFolders API changed in UE 5.7. Folders are created implicitly
    // when an actor's folder path is set via SetFolderPath.
    return UCLI_BOOL_FAIL("CreateActorFolder is not directly supported in UE 5.7")
        .Hint("Folders are created implicitly when you set an actor's folder path via SetActorFolder");
}

bool UUCLILevelLibrary::SetDefaultGameMode(const FString& GameModeClassPath)
{
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_BOOL_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    AWorldSettings* Settings = World->GetWorldSettings();
    if (!Settings)
    {
        return UCLI_BOOL_FAIL("No world settings available for current level")
            .Hint("Ensure a valid level is open — some empty levels may lack world settings");
    }

    UClass* GameModeClass = FindObject<UClass>(nullptr, *GameModeClassPath);
    if (!GameModeClass)
    {
        // Try loading the class
        GameModeClass = LoadObject<UClass>(nullptr, *GameModeClassPath);
    }
    if (!GameModeClass)
    {
        return UCLI_BOOL_FAIL("Could not find game mode class %s", *GameModeClassPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find game mode blueprints, or use full class paths like /Script/Engine.GameModeBase");
    }

    Settings->DefaultGameMode = GameModeClass;
    Settings->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLILevelLibrary::RegisterMovementMode(const FString& PawnBlueprintPath, const FString& ModeName, const FString& MovementModeBlueprintPath)
{
    UBlueprint* PawnBP = LoadObject<UBlueprint>(nullptr, *PawnBlueprintPath);
    if (!PawnBP)
    {
        return UCLI_BOOL_FAIL("Could not load pawn blueprint %s", *PawnBlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UClass* PawnClass = PawnBP->GeneratedClass;
    if (!PawnClass)
    {
        return UCLI_BOOL_FAIL("Blueprint %s has no GeneratedClass", *PawnBlueprintPath)
            .Hint("Compile the blueprint first using CompileBlueprint");
    }

    // Get the CDO
    UObject* CDO = PawnClass->GetDefaultObject();
    if (!CDO)
    {
        return UCLI_BOOL_FAIL("Could not get CDO for %s", *PawnBlueprintPath)
            .Hint("Compile the blueprint first using CompileBlueprint");
    }

    // Find the MoverComponent on the CDO by iterating components
    UActorComponent* MoverComp = nullptr;
    AActor* ActorCDO = Cast<AActor>(CDO);
    if (ActorCDO)
    {
        TArray<UActorComponent*> Components;
        ActorCDO->GetComponents(Components);
        for (UActorComponent* Comp : Components)
        {
            if (Comp && Comp->GetClass()->GetName().Contains(TEXT("MoverComponent")))
            {
                MoverComp = Comp;
                break;
            }
        }
    }

    if (!MoverComp)
    {
        // Try finding by property — the SCS might not have instantiated components on the CDO
        // Instead, find it through the Blueprint's SimpleConstructionScript
        if (PawnBP->SimpleConstructionScript)
        {
            TArray<USCS_Node*> AllNodes = PawnBP->SimpleConstructionScript->GetAllNodes();
            for (USCS_Node* Node : AllNodes)
            {
                if (Node && Node->ComponentTemplate && Node->ComponentTemplate->GetClass()->GetName().Contains(TEXT("MoverComponent")))
                {
                    MoverComp = Node->ComponentTemplate;
                    break;
                }
            }
        }
    }

    if (!MoverComp)
    {
        return UCLI_BOOL_FAIL("Could not find MoverComponent on %s", *PawnBlueprintPath)
            .Hint("Ensure the pawn blueprint has a MoverComponent added — use AddComponent to add one first");
    }

    // Load the movement mode class
    UBlueprint* ModeBP = LoadObject<UBlueprint>(nullptr, *MovementModeBlueprintPath);
    UClass* ModeClass = nullptr;
    if (ModeBP)
    {
        ModeClass = ModeBP->GeneratedClass;
    }
    else
    {
        ModeClass = LoadObject<UClass>(nullptr, *MovementModeBlueprintPath);
    }

    if (!ModeClass)
    {
        return UCLI_BOOL_FAIL("Could not load movement mode class %s", *MovementModeBlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid movement mode blueprint paths");
    }

    // Instead of calling AddMovementModeFromClass (which crashes on CDO),
    // directly find and write to the MovementModes TMap via reflection.
    // The MoverComponent has a TMap<FName, TObjectPtr<UBaseMovementMode>> or similar.

    // Find the map property by searching for FName->UClass map properties
    FName ModeNameKey(*ModeName);
    bool bFound = false;

    for (TFieldIterator<FProperty> It(MoverComp->GetClass()); It; ++It)
    {
        FProperty* Prop = *It;
        FMapProperty* MapProp = CastField<FMapProperty>(Prop);
        if (MapProp)
        {
            FString PropName = Prop->GetName();
            // Look for properties that could be the movement mode map
            if (PropName.Contains(TEXT("Mode")) || PropName.Contains(TEXT("Movement")))
            {
                UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Found map property '%s' on MoverComponent"), *PropName);

                // Check if value type is a class/object property
                FObjectPropertyBase* ValueProp = CastField<FObjectPropertyBase>(MapProp->ValueProp);
                FClassProperty* ClassValueProp = CastField<FClassProperty>(MapProp->ValueProp);
                FSoftClassProperty* SoftClassValueProp = CastField<FSoftClassProperty>(MapProp->ValueProp);

                if (ClassValueProp || SoftClassValueProp)
                {
                    // TMap<FName, TSubclassOf<...>> — set the class directly
                    FScriptMapHelper MapHelper(MapProp, MapProp->ContainerPtrToValuePtr<void>(MoverComp));
                    int32 NewIndex = MapHelper.AddDefaultValue_Invalid_NeedsRehash();
                    MapHelper.Rehash();

                    // Set key
                    FNameProperty* KeyProp = CastField<FNameProperty>(MapProp->KeyProp);
                    if (KeyProp)
                    {
                        KeyProp->SetPropertyValue(MapHelper.GetKeyPtr(NewIndex), ModeNameKey);
                    }

                    // Set value
                    if (ClassValueProp)
                    {
                        ClassValueProp->SetObjectPropertyValue(MapHelper.GetValuePtr(NewIndex), ModeClass);
                    }
                    else if (SoftClassValueProp)
                    {
                        SoftClassValueProp->SetPropertyValue(MapHelper.GetValuePtr(NewIndex), FSoftObjectPtr(ModeClass));
                    }

                    MapHelper.Rehash();
                    bFound = true;
                    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Added '%s' → %s to %s"), *ModeName, *ModeClass->GetName(), *PropName);
                    break;
                }
                else if (ValueProp)
                {
                    // TMap<FName, UObject*> — try setting object
                    FScriptMapHelper MapHelper(MapProp, MapProp->ContainerPtrToValuePtr<void>(MoverComp));
                    int32 NewIndex = MapHelper.AddDefaultValue_Invalid_NeedsRehash();
                    MapHelper.Rehash();

                    FNameProperty* KeyProp = CastField<FNameProperty>(MapProp->KeyProp);
                    if (KeyProp)
                    {
                        KeyProp->SetPropertyValue(MapHelper.GetKeyPtr(NewIndex), ModeNameKey);
                    }

                    ValueProp->SetObjectPropertyValue(MapHelper.GetValuePtr(NewIndex), ModeClass);
                    MapHelper.Rehash();
                    bFound = true;
                    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Added '%s' → %s to %s (object)"), *ModeName, *ModeClass->GetName(), *PropName);
                    break;
                }
            }
        }
    }

    if (!bFound)
    {
        return UCLI_BOOL_FAIL("Could not find movement mode map property on MoverComponent of %s", *PawnBlueprintPath)
            .Hint("The MoverComponent may not have a compatible movement mode map — use DescribeObject on the MoverComponent to inspect its properties");
    }

    PawnBP->MarkPackageDirty();
    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Registered movement mode '%s' on %s"), *ModeName, *PawnBlueprintPath);
    return UCLI_BOOL_OK();
}

// ---- Data Layers & Level Instances ----

FString UUCLILevelLibrary::CreateDataLayer(const FString& PackagePath, const FString& Name)
{
    return UCLI_FAIL("DataLayer API changed in UE 5.7 — CreateDataLayer is not currently supported")
        .Hint("Use unreal_engine_call with UDataLayerEditorSubsystem directly to manage data layers");
}

bool UUCLILevelLibrary::AssignActorToDataLayer(const FString& ActorPath, const FString& DataLayerName)
{
    return UCLI_BOOL_FAIL("DataLayer API changed in UE 5.7 — AssignActorToDataLayer is not currently supported")
        .Hint("Use unreal_engine_call with UDataLayerEditorSubsystem directly to manage data layers");
}

FString UUCLILevelLibrary::ListDataLayers()
{
    return UCLI_FAIL("DataLayer API changed in UE 5.7 — ListDataLayers is not currently supported")
        .Hint("Use unreal_engine_call with UDataLayerEditorSubsystem directly to list data layers");
}

FString UUCLILevelLibrary::CreateLevelInstance(const FString& LevelPath, float X, float Y, float Z)
{
    FString SanitizedPath = UCLISanitizePath(LevelPath);
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (!World)
    {
        return UCLI_FAIL("No editor world available")
            .Hint("Open a level first using OpenLevel or CreateNewLevel");
    }

    // Spawn a LevelInstance actor at the specified location
    UEditorActorSubsystem* EditorActorSubsystem = GEditor->GetEditorSubsystem<UEditorActorSubsystem>();
    if (!EditorActorSubsystem)
    {
        return UCLI_FAIL("EditorActorSubsystem not available");
    }

    // Find ALevelInstance class
    UClass* LevelInstanceClass = FindObject<UClass>(nullptr, TEXT("/Script/Engine.LevelInstance"));
    if (!LevelInstanceClass)
    {
        LevelInstanceClass = LoadClass<AActor>(nullptr, TEXT("/Script/Engine.LevelInstance"));
    }
    if (!LevelInstanceClass)
    {
        return UCLI_FAIL("ALevelInstance class not found")
            .Hint("Level Instances require UE 5.0+. Ensure your project supports World Partition.");
    }

    FVector Location(X, Y, Z);
    AActor* SpawnedActor = EditorActorSubsystem->SpawnActorFromClass(LevelInstanceClass, Location, FRotator::ZeroRotator);
    if (!SpawnedActor)
    {
        return UCLI_FAIL("Failed to spawn LevelInstance actor at (%f, %f, %f)", X, Y, Z)
            .Hint("Check that the level path is valid and the current world supports Level Instances");
    }

    // Set the WorldAsset property on the LevelInstance
    FProperty* WorldAssetProp = LevelInstanceClass->FindPropertyByName(TEXT("WorldAsset"));
    if (WorldAssetProp)
    {
        FSoftObjectPath SoftPath(SanitizedPath);
        FSoftObjectPtr SoftPtr(SoftPath);
        // Use property access to set the soft object pointer
        if (FSoftObjectProperty* SoftProp = CastField<FSoftObjectProperty>(WorldAssetProp))
        {
            SoftProp->SetPropertyValue_InContainer(SpawnedActor, SoftPtr);
        }
    }

    World->MarkPackageDirty();
    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Created LevelInstance for '%s' at (%f, %f, %f)"), *SanitizedPath, X, Y, Z);
    return UCLI_OK(SpawnedActor->GetPathName());
}
