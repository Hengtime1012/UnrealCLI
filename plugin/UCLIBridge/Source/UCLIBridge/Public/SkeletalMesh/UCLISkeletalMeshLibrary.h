#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLISkeletalMeshLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLISkeletalMeshLibrary : public UBlueprintFunctionLibrary
{
	GENERATED_BODY()

public:
	/** Adds a socket to a skeleton on a specified bone. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool AddSocket(const FString& SkeletonPath, const FString& SocketName, const FString& BoneName, float LocationX, float LocationY, float LocationZ);

	/** Sets full transform (location, rotation, scale) on an existing socket. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetSocketTransform(const FString& SkeletonPath, const FString& SocketName, float LocX, float LocY, float LocZ, float RotPitch, float RotYaw, float RotRoll, float ScaleX, float ScaleY, float ScaleZ);

	/** Adds a virtual bone between two existing bones. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool AddVirtualBone(const FString& SkeletonPath, const FString& SourceBoneName, const FString& TargetBoneName, const FString& VirtualBoneName);

	/** Lists all sockets on a skeleton. Returns comma-separated socket names. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static FString ListSockets(const FString& SkeletonPath);

	/** Gets which bone a socket is attached to. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static FString GetSocketBone(const FString& SkeletonPath, const FString& SocketName);

	/** Sets the preview mesh for a skeleton asset. */
	UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
	static bool SetSkeletonPreviewMesh(const FString& SkeletonPath, const FString& SkeletalMeshPath);
};
