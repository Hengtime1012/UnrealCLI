#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIAnimationLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIAnimationLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create an AnimMontage from a skeleton. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateAnimMontage(const FString& SkeletonPath, const FString& PackagePath, const FString& Name);

    /** Add a section to a montage at the given start time. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddMontageSection(const FString& MontagePath, const FString& SectionName, float StartTime);

    /** Create a 1D BlendSpace from a skeleton. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateBlendSpace1D(const FString& SkeletonPath, const FString& PackagePath, const FString& Name);

    /** Create a 2D BlendSpace from a skeleton. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateBlendSpace(const FString& SkeletonPath, const FString& PackagePath, const FString& Name);

    /** Add a sample to a BlendSpace. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddBlendSpaceSample(const FString& BlendSpacePath, const FString& AnimSequencePath, float X, float Y);

    /** Set a property on an animation asset via reflection. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetAnimProperty(const FString& AnimAssetPath, const FString& PropertyName, const FString& ValueJson);

    // ---- NEW FUNCTIONS ----

    /** Adds an animation notify to a montage at a given time. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddAnimNotify(const FString& MontagePath, const FString& NotifyName, float Time);

    /** Adds a notify state (has duration) to a montage. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddAnimNotifyState(const FString& MontagePath, const FString& NotifyStateName, float StartTime, float EndTime);

    /** Removes a notify by name from a montage. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveAnimNotify(const FString& MontagePath, const FString& NotifyName);

    /** Sets the slot name for a montage. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMontageSlot(const FString& MontagePath, const FString& SlotName);

    /** Sets blend in time for a montage. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddMontageBlendIn(const FString& MontagePath, float BlendInTime);

    /** Sets blend out time for a montage. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddMontageBlendOut(const FString& MontagePath, float BlendOutTime);

    /** Creates an Animation Blueprint. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateAnimBlueprintAsset(const FString& SkeletonPath, const FString& PackagePath, const FString& Name);

    /** Adds a state to an AnimBP state machine. Returns state GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddAnimBPState(const FString& AnimBPPath, const FString& StateName, const FString& AnimAssetPath, int32 PosX, int32 PosY);

    /** Adds a transition between states in an AnimBP. Returns transition GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddAnimBPTransition(const FString& AnimBPPath, const FString& FromState, const FString& ToState);

    /** Adds or modifies a curve on an animation asset. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetAnimCurve(const FString& AnimAssetPath, const FString& CurveName, const FString& CurveType);

    /** Creates an Anim Composite. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddAnimComposite(const FString& SkeletonPath, const FString& PackagePath, const FString& Name);

    /** Sets axis label and range for a blend space. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetBlendSpaceAxis(const FString& BlendSpacePath, const FString& Axis, const FString& Label, float Min, float Max);

    /** Creates a Pose Asset from an animation. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreatePoseAsset(const FString& AnimAssetPath, const FString& PackagePath, const FString& Name);

    /** Sets section properties (next section link) on a montage. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMontageSection(const FString& MontagePath, const FString& SectionName, const FString& NextSectionName);

    // ---- POSE SEARCH ----

    /** Creates a Pose Search Schema asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreatePoseSearchSchema(const FString& SkeletonPath, const FString& PackagePath, const FString& Name);

    /** Sets the sample rate on a Pose Search Schema. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPoseSearchSchemaSampleRate(const FString& SchemaPath, int32 SampleRate);

    /** Sets the data preprocessor on a Pose Search Schema. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPoseSearchSchemaPreprocessor(const FString& SchemaPath, const FString& Preprocessor);

    /** Sets whether to add data padding on a Pose Search Schema. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPoseSearchSchemaDataPadding(const FString& SchemaPath, bool bAddDataPadding);

    // ---- GAP ANALYSIS: Fine-grained operations ----

    // -- Montage Section Operations --

    /** Remove a section from a montage by name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveMontageSection(const FString& MontagePath, const FString& SectionName);

    /** Move a montage section to a new start time. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool MoveMontageSection(const FString& MontagePath, const FString& SectionName, float NewStartTime);

    /** Get the start time of a montage section. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static float GetMontageSectionTime(const FString& MontagePath, const FString& SectionName);

    /** Set the start time of a montage section. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMontageSectionTime(const FString& MontagePath, const FString& SectionName, float NewTime);

    /** List all montage sections as comma-separated "SectionName:StartTime" pairs. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListMontageSections(const FString& MontagePath);

    // -- Montage Slot Operations --

    /** Create a new slot track on a montage. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool CreateMontageSlot(const FString& MontagePath, const FString& SlotName);

    /** Remove a slot track from a montage by name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveMontageSlot(const FString& MontagePath, const FString& SlotName);

    /** List all slot track names on a montage, comma-separated. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListMontageSlots(const FString& MontagePath);

    // -- Notify Positioning --

    /** Set the trigger time of a montage notify by name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMontageNotifyTime(const FString& MontagePath, const FString& NotifyName, float NewTime);

    /** Get the trigger time of a montage notify by name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static float GetMontageNotifyTime(const FString& MontagePath, const FString& NotifyName);

    /** Set the duration of a montage notify state by name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMontageNotifyStateDuration(const FString& MontagePath, const FString& NotifyName, float Duration);

    // -- Blend Space Sample Operations --

    /** Remove a sample from a blend space by index. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveBlendSpaceSample(const FString& BlendSpacePath, int32 SampleIndex);

    /** Move a blend space sample to new coordinates. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool MoveBlendSpaceSample(const FString& BlendSpacePath, int32 SampleIndex, float NewX, float NewY);

    /** Replace the animation on an existing blend space sample. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool ReplaceBlendSpaceSample(const FString& BlendSpacePath, int32 SampleIndex, const FString& NewAnimSequencePath);

    /** Get the number of samples in a blend space. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static int32 GetBlendSpaceSampleCount(const FString& BlendSpacePath);

    /** Get info about a blend space sample as JSON (animation path, X, Y). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString GetBlendSpaceSampleInfo(const FString& BlendSpacePath, int32 SampleIndex);

    // -- AnimBP State Machine Operations --

    /** Remove a state from an AnimBP state machine by GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveAnimBPState(const FString& AnimBPPath, const FString& StateGUID);

    /** Rename a state in an AnimBP state machine by GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RenameAnimBPState(const FString& AnimBPPath, const FString& StateGUID, const FString& NewName);

    /** Move a state node in an AnimBP state machine by GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool MoveAnimBPState(const FString& AnimBPPath, const FString& StateGUID, int32 NewPosX, int32 NewPosY);

    /** Remove a transition from an AnimBP state machine by GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveAnimBPTransition(const FString& AnimBPPath, const FString& TransitionGUID);

    // -- Animation Curve Key Operations --

    /** Add a key to a curve on an animation asset. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddAnimCurveKey(const FString& AnimAssetPath, const FString& CurveName, float Time, float Value);

    /** Remove a key from a curve on an animation asset at a specified time. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveAnimCurveKey(const FString& AnimAssetPath, const FString& CurveName, float Time);

    // ---- POSE SEARCH DATABASE ----

    /** Creates a Pose Search Database asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreatePoseSearchDatabase(const FString& PackagePath, const FString& Name, const FString& SchemaPath);

    /** Adds an animation asset to a Pose Search Database. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddAnimToPoseSearchDatabase(const FString& DatabasePath, const FString& AnimSequencePath);

    /** Removes an animation asset from a Pose Search Database. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveAnimFromPoseSearchDatabase(const FString& DatabasePath, const FString& AnimSequencePath);

    /** Lists animation assets in a Pose Search Database, comma-separated. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListPoseSearchDatabaseAnims(const FString& DatabasePath);

    /** Sets the Schema on a Pose Search Database. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPoseSearchDatabaseSchema(const FString& DatabasePath, const FString& SchemaPath);

    /** Adds a feature channel to a Pose Search Schema. ChannelClass: Pose, Trajectory, Padding, Distance, TimeToEvent. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddSchemaChannel(const FString& SchemaPath, const FString& ChannelClass);

    // ---- MOTION MATCHING NODE ----

    /** Adds a Motion Matching node to a state in an AnimBP. Returns node GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddMotionMatchingNode(const FString& AnimBPPath, const FString& StateName, const FString& DatabasePath, int32 PosX, int32 PosY);
};
