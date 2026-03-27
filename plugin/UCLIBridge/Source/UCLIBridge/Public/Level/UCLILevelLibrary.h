#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLILevelLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLILevelLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Creates a new empty level/map. Returns the asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateNewLevel(const FString& PackagePath, const FString& Name);

    /** Opens a level in the editor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool OpenLevel(const FString& LevelPath);

    /** Saves the current level. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SaveCurrentLevel();

    /** Gets the name of the current level. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString GetCurrentLevelName();

    /** Adds a streaming sub-level to the current world. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddLevelToWorld(const FString& LevelPath);

    /** Removes a streaming sub-level from the current world. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveLevelFromWorld(const FString& LevelPath);

    /** Shows/hides a sub-level. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetLevelVisibility(const FString& LevelPath, bool bVisible);

    /** Sets world gravity (Z axis). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWorldGravity(float GravityZ);

    /** Sets kill volume / world bounds. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetLevelBounds(float MinX, float MinY, float MinZ, float MaxX, float MaxY, float MaxZ);

    /** Duplicates an actor. Returns the new actor path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString DuplicateActor(const FString& ActorPath);

    /** Deletes an actor from the level. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool DeleteActor(const FString& ActorPath);

    /** Renames/relabels an actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RenameActor(const FString& ActorPath, const FString& NewLabel);

    /** Sets scale on an actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetActorScale(const FString& ActorPath, float ScaleX, float ScaleY, float ScaleZ);

    /** Attaches one actor to another. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AttachActorToActor(const FString& ChildPath, const FString& ParentPath);

    /** Detaches an actor from its parent. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool DetachActor(const FString& ActorPath);

    /** Groups selected actors by path (comma-separated). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool GroupActors(const FString& ActorPaths);

    /** Adds a tag to an actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetActorTag(const FString& ActorPath, const FString& Tag);

    /** Sets mobility (Static, Stationary, Movable) on an actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetActorMobility(const FString& ActorPath, const FString& Mobility);

    /** Adds a component to an actor. Returns the component path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddComponent(const FString& ActorPath, const FString& ComponentClass, const FString& ComponentName);

    /** Removes a component from an actor. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveComponent(const FString& ActorPath, const FString& ComponentName);

    // ---- P2: Level Streaming & World Partition ----

    /** Creates a streaming level and adds it to the world at a given position. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool CreateStreamingLevel(const FString& LevelPath, float TransformX, float TransformY, float TransformZ);

    /** Sets the visibility of a streaming level. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetStreamingLevelVisibility(const FString& LevelPath, bool bVisible);

    /** Sets the transform offset of a streaming level. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetStreamingLevelTransform(const FString& LevelPath, float X, float Y, float Z);

    /** Unloads a streaming level by setting ShouldBeLoaded and ShouldBeVisible to false. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool UnloadStreamingLevel(const FString& LevelPath);

    /** Gets the state of a streaming level as JSON. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString GetStreamingLevelState(const FString& LevelPath);

    /** Sets an actor's folder path in the world outliner. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetActorFolder(const FString& ActorPath, const FString& FolderPath);

    /** Creates a folder in the world outliner. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool CreateActorFolder(const FString& FolderPath);

    /** Sets the default game mode for the current world. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetDefaultGameMode(const FString& GameModeClassPath);
    /** Registers a movement mode on a Blueprint's MoverComponent (bypasses DisableEditOnInstance). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RegisterMovementMode(const FString& PawnBlueprintPath, const FString& ModeName, const FString& MovementModeBlueprintPath);

    // ---- P3: Data Layers & World Partition ----

    /** Creates a new Data Layer asset. Returns the asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateDataLayer(const FString& PackagePath, const FString& Name);

    /** Assigns an actor to a Data Layer by name. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AssignActorToDataLayer(const FString& ActorPath, const FString& DataLayerName);

    /** Lists all Data Layers in the current world. Returns JSON. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListDataLayers();

    /** Creates a Level Instance from a level asset at a given location. Returns the actor path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateLevelInstance(const FString& LevelPath, float X, float Y, float Z);
};
