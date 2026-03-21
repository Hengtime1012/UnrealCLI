#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIControlRigLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIControlRigLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** Create a Control Rig Blueprint from a skeleton. Returns asset path. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static FString CreateControlRig(const FString& SkeletonPath, const FString& PackagePath, const FString& Name);

	/** Add a control element to the rig hierarchy. ControlType: Transform, Float, Integer, Vector2D, Bool. Returns control name. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static FString AddControl(const FString& ControlRigPath, const FString& ControlName, const FString& ControlType, const FString& BoneName);

	/** Add a bone to the rig hierarchy. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool AddBone(const FString& ControlRigPath, const FString& BoneName, const FString& ParentBoneName);

	/** Set a control's initial/default value from JSON. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetControlValue(const FString& ControlRigPath, const FString& ControlName, const FString& ValueJson);

	/** List all controls in the rig. Returns comma-separated control names. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static FString ListControls(const FString& ControlRigPath);

	/** List all bones in the rig. Returns comma-separated bone names. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static FString ListBones(const FString& ControlRigPath);

	/** Compile the Control Rig Blueprint. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool CompileControlRig(const FString& ControlRigPath);

	/** Set parent-child relationship between controls. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetControlParent(const FString& ControlRigPath, const FString& ControlName, const FString& ParentName);
};
