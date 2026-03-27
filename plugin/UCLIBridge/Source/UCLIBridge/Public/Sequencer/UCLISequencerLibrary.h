#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLISequencerLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLISequencerLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a new Level Sequence asset. Returns the asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateLevelSequence(const FString& PackagePath, const FString& Name);

    /** Bind an actor to the sequence. Returns the binding GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddBindingTrack(const FString& SequencePath, const FString& ActorPath);

    /** Add a 3D transform track+section to a binding. Returns a section handle string. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddTransformSection(const FString& SequencePath, const FString& BindingGuid);

    /** Add a property track to a binding. Returns a track GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddPropertyTrack(const FString& SequencePath, const FString& BindingGuid, const FString& PropertyPath);

    /** Add a keyframe to a track. ValueJson contains the value data. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddKeyframe(const FString& SequencePath, const FString& TrackGuid, float TimeInSeconds, const FString& ValueJson);

    /** Set the playback range of a sequence in seconds. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPlaybackRange(const FString& SequencePath, float StartSeconds, float EndSeconds);

    /** Add a camera cut track to the sequence. Returns track GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddCameraCutTrack(const FString& SequencePath);

    /** Add a camera binding to the camera cut track. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddCameraCutSection(const FString& SequencePath, const FString& CameraActorPath, float StartSeconds, float EndSeconds);

    /** Add an audio track to the sequence. Returns track GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddAudioTrack(const FString& SequencePath, const FString& SoundAssetPath);

    /** Add an event track to a binding. Returns track GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddEventTrack(const FString& SequencePath, const FString& BindingGuid);

    /** Add a sub-sequence section. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddSubSequence(const FString& SequencePath, const FString& SubSequencePath, float StartSeconds, float EndSeconds);

    /** Add a fade track. Returns track GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddFadeTrack(const FString& SequencePath);

    /** Set the display frame rate of a sequence. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetSequenceFrameRate(const FString& SequencePath, int32 Numerator, int32 Denominator);

    /** Add a visibility track to a binding. Returns track GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddVisibilityTrack(const FString& SequencePath, const FString& BindingGuid);

    /** List all possessable/spawnable bindings. Returns comma-separated Guid:Name pairs. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListBindings(const FString& SequencePath);

    /** Remove a track by its signature GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveTrack(const FString& SequencePath, const FString& TrackGuid);

    // ---- P2: Sequencer Key Interpolation ----

    /** Sets the interpolation mode on a key. Mode: Linear, Cubic, Constant, Auto. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetKeyInterpolation(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex, const FString& Interpolation);

    /** Gets the interpolation mode name of a key. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString GetKeyInterpolation(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex);

    /** Sets the arrive and leave tangent values on a key. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetKeyTangent(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex, float ArriveTangent, float LeaveTangent);

    /** Returns the number of keys on the first channel of a track. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static int32 GetKeyCount(const FString& SequencePath, const FString& TrackGuid);

    /** Returns the time in seconds of a specific key. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static float GetKeyTime(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex);

    /** Moves a key to a new time. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetKeyTime(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex, float NewTime);

    // ---- P3: Sequencer Track Management ----

    /** List all tracks in a sequence. Returns JSON array of {name, type, guid} objects. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListSequenceTracks(const FString& SequencePath);

    /** Set a user-friendly display name on a track. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetTrackDisplayName(const FString& SequencePath, const FString& TrackGuid, const FString& DisplayName);
};
