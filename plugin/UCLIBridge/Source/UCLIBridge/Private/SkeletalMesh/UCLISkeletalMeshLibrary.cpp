#include "SkeletalMesh/UCLISkeletalMeshLibrary.h"

#include "Animation/Skeleton.h"
#include "Engine/SkeletalMeshSocket.h"
#include "Engine/SkeletalMesh.h"
#include "UCLIResponse.h"

bool UUCLISkeletalMeshLibrary::AddSocket(const FString& SkeletonPath, const FString& SocketName, const FString& BoneName, float LocationX, float LocationY, float LocationZ)
{
	USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
	if (!Skeleton)
	{
		return UCLI_BOOL_FAIL("Could not find skeleton %s", *SkeletonPath)
			.Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
	}

	// Check if socket already exists
	if (Skeleton->FindSocket(FName(*SocketName)))
	{
		return UCLI_BOOL_FAIL("Socket %s already exists on skeleton %s", *SocketName, *SkeletonPath)
			.Hint("Use ListSockets to see existing sockets, or use a different socket name");
	}

	// Verify bone exists
	int32 BoneIndex = Skeleton->GetReferenceSkeleton().FindBoneIndex(FName(*BoneName));
	if (BoneIndex == INDEX_NONE)
	{
		return UCLI_BOOL_FAIL("Bone %s not found on skeleton %s", *BoneName, *SkeletonPath)
			.Hint("Use DescribeObject to list available bones on the skeleton");
	}

	USkeletalMeshSocket* NewSocket = NewObject<USkeletalMeshSocket>(Skeleton);
	NewSocket->SocketName = FName(*SocketName);
	NewSocket->BoneName = FName(*BoneName);
	NewSocket->RelativeLocation = FVector(LocationX, LocationY, LocationZ);

	Skeleton->Sockets.Add(NewSocket);
	Skeleton->MarkPackageDirty();

	UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Added socket %s to bone %s on skeleton %s"), *SocketName, *BoneName, *SkeletonPath);
	return UCLI_BOOL_OK();
}

bool UUCLISkeletalMeshLibrary::SetSocketTransform(const FString& SkeletonPath, const FString& SocketName, float LocX, float LocY, float LocZ, float RotPitch, float RotYaw, float RotRoll, float ScaleX, float ScaleY, float ScaleZ)
{
	USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
	if (!Skeleton)
	{
		return UCLI_BOOL_FAIL("Could not find skeleton %s", *SkeletonPath)
			.Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
	}

	USkeletalMeshSocket* Socket = Skeleton->FindSocket(FName(*SocketName));
	if (!Socket)
	{
		return UCLI_BOOL_FAIL("Socket %s not found on skeleton %s", *SocketName, *SkeletonPath)
			.Hint("Use ListSockets to see existing sockets");
	}

	Socket->RelativeLocation = FVector(LocX, LocY, LocZ);
	Socket->RelativeRotation = FRotator(RotPitch, RotYaw, RotRoll);
	Socket->RelativeScale = FVector(ScaleX, ScaleY, ScaleZ);

	Skeleton->MarkPackageDirty();

	UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Set transform on socket %s"), *SocketName);
	return UCLI_BOOL_OK();
}

bool UUCLISkeletalMeshLibrary::AddVirtualBone(const FString& SkeletonPath, const FString& SourceBoneName, const FString& TargetBoneName, const FString& VirtualBoneName)
{
	USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
	if (!Skeleton)
	{
		return UCLI_BOOL_FAIL("Could not find skeleton %s", *SkeletonPath)
			.Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
	}

	FName NewVBoneName;
	bool bSuccess = Skeleton->AddNewVirtualBone(FName(*SourceBoneName), FName(*TargetBoneName), NewVBoneName);
	if (!bSuccess)
	{
		return UCLI_BOOL_FAIL("Failed to add virtual bone from %s to %s on skeleton %s", *SourceBoneName, *TargetBoneName, *SkeletonPath)
			.Hint("Ensure both source and target bone names exist on the skeleton");
	}

	// Rename if a custom name was provided
	if (!VirtualBoneName.IsEmpty())
	{
		Skeleton->RenameVirtualBone(NewVBoneName, FName(*VirtualBoneName));
	}

	Skeleton->MarkPackageDirty();

	UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Added virtual bone %s on skeleton %s"), *VirtualBoneName, *SkeletonPath);
	return UCLI_BOOL_OK();
}

FString UUCLISkeletalMeshLibrary::ListSockets(const FString& SkeletonPath)
{
	USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
	if (!Skeleton)
	{
		return UCLI_FAIL("Could not find skeleton %s", *SkeletonPath)
			.Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
	}

	TArray<FString> SocketNames;
	for (USkeletalMeshSocket* Socket : Skeleton->Sockets)
	{
		if (Socket)
		{
			SocketNames.Add(Socket->SocketName.ToString());
		}
	}

	return UCLI_OK(FString::Join(SocketNames, TEXT(",")));
}

FString UUCLISkeletalMeshLibrary::GetSocketBone(const FString& SkeletonPath, const FString& SocketName)
{
	USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
	if (!Skeleton)
	{
		return UCLI_FAIL("Could not find skeleton %s", *SkeletonPath)
			.Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
	}

	USkeletalMeshSocket* Socket = Skeleton->FindSocket(FName(*SocketName));
	if (!Socket)
	{
		return UCLI_FAIL("Socket %s not found on skeleton %s", *SocketName, *SkeletonPath)
			.Hint("Use ListSockets to see existing sockets");
	}

	return UCLI_OK(Socket->BoneName.ToString());
}

bool UUCLISkeletalMeshLibrary::SetSkeletonPreviewMesh(const FString& SkeletonPath, const FString& SkeletalMeshPath)
{
	USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
	if (!Skeleton)
	{
		return UCLI_BOOL_FAIL("Could not find skeleton %s", *SkeletonPath)
			.Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
	}

	USkeletalMesh* Mesh = LoadObject<USkeletalMesh>(nullptr, *SkeletalMeshPath);
	if (!Mesh)
	{
		return UCLI_BOOL_FAIL("Could not find skeletal mesh %s", *SkeletalMeshPath)
			.Hint("Use FindAssets with ClassFilter=SkeletalMesh to find valid skeletal mesh paths");
	}

	Skeleton->SetPreviewMesh(Mesh);
	Skeleton->MarkPackageDirty();

	UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Set preview mesh %s on skeleton %s"), *SkeletalMeshPath, *SkeletonPath);
	return UCLI_BOOL_OK();
}
