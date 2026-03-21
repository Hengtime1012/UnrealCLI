#include "StaticMesh/UCLIStaticMeshLibrary.h"

#include "Engine/StaticMesh.h"
#include "Materials/MaterialInterface.h"
#include "PhysicsEngine/BodySetup.h"
#include "StaticMeshResources.h"
#include "MeshDescription.h"
#include "UCLIResponse.h"

bool UUCLIStaticMeshLibrary::SetNaniteEnabled(const FString& StaticMeshPath, bool bEnabled)
{
	UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *StaticMeshPath);
	if (!Mesh)
	{
		return UCLI_BOOL_FAIL("Could not find static mesh %s", *StaticMeshPath)
			.Hint("Use FindAssets with ClassFilter=StaticMesh to find valid static mesh paths");
	}

	Mesh->NaniteSettings.bEnabled = bEnabled;
	Mesh->MarkPackageDirty();

	UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Set Nanite %s on %s"), bEnabled ? TEXT("enabled") : TEXT("disabled"), *StaticMeshPath);
	return UCLI_BOOL_OK();
}

bool UUCLIStaticMeshLibrary::SetCollisionComplexity(const FString& StaticMeshPath, const FString& Complexity)
{
	UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *StaticMeshPath);
	if (!Mesh)
	{
		return UCLI_BOOL_FAIL("Could not find static mesh %s", *StaticMeshPath)
			.Hint("Use FindAssets with ClassFilter=StaticMesh to find valid static mesh paths");
	}

	UBodySetup* BodySetup = Mesh->GetBodySetup();
	if (!BodySetup)
	{
		return UCLI_BOOL_FAIL("No BodySetup on static mesh %s", *StaticMeshPath)
			.Hint("The mesh may not have physics data — try GenerateSimpleCollision first");
	}

	if (Complexity == TEXT("Default"))
	{
		BodySetup->CollisionTraceFlag = CTF_UseDefault;
	}
	else if (Complexity == TEXT("SimpleAndComplex"))
	{
		BodySetup->CollisionTraceFlag = CTF_UseSimpleAndComplex;
	}
	else if (Complexity == TEXT("UseSimpleAsComplex"))
	{
		BodySetup->CollisionTraceFlag = CTF_UseSimpleAsComplex;
	}
	else if (Complexity == TEXT("UseComplexAsSimple"))
	{
		BodySetup->CollisionTraceFlag = CTF_UseComplexAsSimple;
	}
	else
	{
		return UCLI_BOOL_FAIL("Unknown collision complexity: %s", *Complexity)
			.Hint("Use Default, SimpleAndComplex, UseSimpleAsComplex, or UseComplexAsSimple");
	}

	Mesh->MarkPackageDirty();

	UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Set collision complexity to %s on %s"), *Complexity, *StaticMeshPath);
	return UCLI_BOOL_OK();
}

bool UUCLIStaticMeshLibrary::GenerateSimpleCollision(const FString& StaticMeshPath, const FString& ShapeType)
{
	UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *StaticMeshPath);
	if (!Mesh)
	{
		return UCLI_BOOL_FAIL("Could not find static mesh %s", *StaticMeshPath)
			.Hint("Use FindAssets with ClassFilter=StaticMesh to find valid static mesh paths");
	}

	UBodySetup* BodySetup = Mesh->GetBodySetup();
	if (!BodySetup)
	{
		Mesh->CreateBodySetup();
		BodySetup = Mesh->GetBodySetup();
		if (!BodySetup)
		{
			return UCLI_BOOL_FAIL("Failed to create BodySetup for %s", *StaticMeshPath)
				.Hint("The mesh may be in an invalid state — try reimporting it");
		}
	}

	// Clear existing simple collision
	BodySetup->RemoveSimpleCollision();

	if (ShapeType == TEXT("Box"))
	{
		// Add box collision from bounding box
		FBox BoundingBox = Mesh->GetBoundingBox();
		FVector Center = BoundingBox.GetCenter();
		FVector Extent = BoundingBox.GetExtent();

		FKBoxElem BoxElem;
		BoxElem.Center = Center;
		BoxElem.X = Extent.X * 2.0f;
		BoxElem.Y = Extent.Y * 2.0f;
		BoxElem.Z = Extent.Z * 2.0f;
		BodySetup->AggGeom.BoxElems.Add(BoxElem);
	}
	else if (ShapeType == TEXT("Sphere"))
	{
		FBox BoundingBox = Mesh->GetBoundingBox();
		FVector Center = BoundingBox.GetCenter();
		float Radius = BoundingBox.GetExtent().GetMax();

		FKSphereElem SphereElem;
		SphereElem.Center = Center;
		SphereElem.Radius = Radius;
		BodySetup->AggGeom.SphereElems.Add(SphereElem);
	}
	else if (ShapeType == TEXT("Capsule"))
	{
		FBox BoundingBox = Mesh->GetBoundingBox();
		FVector Center = BoundingBox.GetCenter();
		FVector Extent = BoundingBox.GetExtent();

		FKSphylElem CapsuleElem;
		CapsuleElem.Center = Center;
		CapsuleElem.Radius = FMath::Max(Extent.X, Extent.Y);
		CapsuleElem.Length = Extent.Z * 2.0f;
		BodySetup->AggGeom.SphylElems.Add(CapsuleElem);
	}
	else if (ShapeType == TEXT("KDOP10") || ShapeType == TEXT("KDOP18") || ShapeType == TEXT("KDOP26"))
	{
		// KDOPs require mesh data processing - use a simplified box approach as fallback
		// The full KDOP generation requires FKDopTree which is internal
		UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: %s generation uses simplified box collision. Use StaticMeshEditorSubsystem for full KDOP support."), *ShapeType);
		FBox BoundingBox = Mesh->GetBoundingBox();
		FVector Center = BoundingBox.GetCenter();
		FVector Extent = BoundingBox.GetExtent();

		FKBoxElem BoxElem;
		BoxElem.Center = Center;
		BoxElem.X = Extent.X * 2.0f;
		BoxElem.Y = Extent.Y * 2.0f;
		BoxElem.Z = Extent.Z * 2.0f;
		BodySetup->AggGeom.BoxElems.Add(BoxElem);
	}
	else
	{
		return UCLI_BOOL_FAIL("Unknown shape type: %s", *ShapeType)
			.Hint("Use Box, Sphere, Capsule, KDOP10, KDOP18, or KDOP26");
	}

	BodySetup->InvalidatePhysicsData();
	BodySetup->CreatePhysicsMeshes();
	Mesh->MarkPackageDirty();

	UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Generated %s collision on %s"), *ShapeType, *StaticMeshPath);
	return UCLI_BOOL_OK();
}

bool UUCLIStaticMeshLibrary::SetLODScreenSize(const FString& StaticMeshPath, int32 LODIndex, float ScreenSize)
{
	UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *StaticMeshPath);
	if (!Mesh)
	{
		return UCLI_BOOL_FAIL("Could not find static mesh %s", *StaticMeshPath)
			.Hint("Use FindAssets with ClassFilter=StaticMesh to find valid static mesh paths");
	}

	if (LODIndex < 0 || LODIndex >= Mesh->GetNumLODs())
	{
		return UCLI_BOOL_FAIL("LOD index %d out of range (mesh has %d LODs)", LODIndex, Mesh->GetNumLODs())
			.Hint("Use GetLODCount to check how many LODs the mesh has");
	}

	FStaticMeshSourceModel& SourceModel = Mesh->GetSourceModel(LODIndex);
	SourceModel.ScreenSize = ScreenSize;

	Mesh->MarkPackageDirty();

	UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Set LOD %d screen size to %f on %s"), LODIndex, ScreenSize, *StaticMeshPath);
	return UCLI_BOOL_OK();
}

int32 UUCLIStaticMeshLibrary::GetLODCount(const FString& StaticMeshPath)
{
	UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *StaticMeshPath);
	if (!Mesh)
	{
		UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Could not find static mesh %s"), *StaticMeshPath);
		return -1;
	}

	return Mesh->GetNumLODs();
}

bool UUCLIStaticMeshLibrary::SetStaticMeshMaterial(const FString& StaticMeshPath, int32 MaterialSlotIndex, const FString& MaterialPath)
{
	UStaticMesh* Mesh = LoadObject<UStaticMesh>(nullptr, *StaticMeshPath);
	if (!Mesh)
	{
		return UCLI_BOOL_FAIL("Could not find static mesh %s", *StaticMeshPath)
			.Hint("Use FindAssets with ClassFilter=StaticMesh to find valid static mesh paths");
	}

	UMaterialInterface* Material = LoadObject<UMaterialInterface>(nullptr, *MaterialPath);
	if (!Material)
	{
		return UCLI_BOOL_FAIL("Could not find material %s", *MaterialPath)
			.Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
	}

	TArray<FStaticMaterial>& StaticMaterials = Mesh->GetStaticMaterials();
	if (MaterialSlotIndex < 0 || MaterialSlotIndex >= StaticMaterials.Num())
	{
		return UCLI_BOOL_FAIL("Material slot index %d out of range (mesh has %d slots)", MaterialSlotIndex, StaticMaterials.Num())
			.Hint("Material slot indices are zero-based — check the mesh's material slot count");
	}

	StaticMaterials[MaterialSlotIndex].MaterialInterface = Material;
	Mesh->MarkPackageDirty();

	UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Set material slot %d to %s on %s"), MaterialSlotIndex, *MaterialPath, *StaticMeshPath);
	return UCLI_BOOL_OK();
}
