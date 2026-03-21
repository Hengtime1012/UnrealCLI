#include "Physics/UCLIPhysicsLibrary.h"

#include "PhysicsEngine/PhysicsAsset.h"
#include "PhysicsEngine/BodySetup.h"
#include "PhysicsEngine/SkeletalBodySetup.h"
#include "PhysicsEngine/ConstraintInstance.h"
#include "PhysicsEngine/PhysicsConstraintTemplate.h"
#include "PhysicalMaterials/PhysicalMaterial.h"
#include "Engine/SkeletalMesh.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "UCLIResponse.h"

// Helper: find a BodySetup by bone name in a PhysicsAsset
static USkeletalBodySetup* FindBodySetupByBoneName(UPhysicsAsset* PhysAsset, const FName& BoneName)
{
    for (USkeletalBodySetup* BodySetup : PhysAsset->SkeletalBodySetups)
    {
        if (BodySetup && BodySetup->BoneName == BoneName)
        {
            return BodySetup;
        }
    }
    return nullptr;
}

// Helper: add a default shape to a BodySetup
static void AddShapeToBodySetup(UBodySetup* BodySetup, const FString& ShapeType, FVector Scale = FVector::OneVector)
{
    BodySetup->RemoveSimpleCollision();

    if (ShapeType.Equals(TEXT("Sphere"), ESearchCase::IgnoreCase))
    {
        FKSphereElem SphereElem;
        SphereElem.Radius = 10.0f * Scale.X;
        BodySetup->AggGeom.SphereElems.Add(SphereElem);
    }
    else if (ShapeType.Equals(TEXT("Capsule"), ESearchCase::IgnoreCase))
    {
        FKSphylElem CapsuleElem;
        CapsuleElem.Radius = 5.0f * Scale.X;
        CapsuleElem.Length = 20.0f * Scale.Z;
        BodySetup->AggGeom.SphylElems.Add(CapsuleElem);
    }
    else if (ShapeType.Equals(TEXT("Box"), ESearchCase::IgnoreCase))
    {
        FKBoxElem BoxElem;
        BoxElem.X = 10.0f * Scale.X;
        BoxElem.Y = 10.0f * Scale.Y;
        BoxElem.Z = 10.0f * Scale.Z;
        BodySetup->AggGeom.BoxElems.Add(BoxElem);
    }
    else
    {
        // Default to capsule
        FKSphylElem CapsuleElem;
        CapsuleElem.Radius = 5.0f;
        CapsuleElem.Length = 20.0f;
        BodySetup->AggGeom.SphylElems.Add(CapsuleElem);
    }
}

FString UUCLIPhysicsLibrary::CreatePhysicsAsset(const FString& SkeletalMeshPath, const FString& PackagePath, const FString& Name)
{
    USkeletalMesh* SkelMesh = LoadObject<USkeletalMesh>(nullptr, *SkeletalMeshPath);
    if (!SkelMesh)
    {
        return UCLI_FAIL("Could not load skeletal mesh: %s", *SkeletalMeshPath)
            .Hint("Use FindAssets with ClassFilter=SkeletalMesh to find valid skeletal mesh paths");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package: %s", *FullPath)
            .Hint("Ensure PackagePath starts with /Game/ and Name contains no special characters");
    }

    UPhysicsAsset* PhysAsset = NewObject<UPhysicsAsset>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!PhysAsset)
    {
        return UCLI_FAIL("Failed to create physics asset: %s", *Name)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to check for existing assets");
    }

    // Create default bodies for each bone in the skeleton
    const FReferenceSkeleton& RefSkeleton = SkelMesh->GetRefSkeleton();
    for (int32 BoneIdx = 0; BoneIdx < RefSkeleton.GetNum(); ++BoneIdx)
    {
        FName BoneName = RefSkeleton.GetBoneName(BoneIdx);

        USkeletalBodySetup* BodySetup = NewObject<USkeletalBodySetup>(PhysAsset, BoneName);
        BodySetup->BoneName = BoneName;

        // Add a default capsule shape
        FKSphylElem CapsuleElem;
        CapsuleElem.Radius = 5.0f;
        CapsuleElem.Length = 10.0f;
        BodySetup->AggGeom.SphylElems.Add(CapsuleElem);

        PhysAsset->SkeletalBodySetups.Add(BodySetup);
    }

    FAssetRegistryModule::AssetCreated(PhysAsset);
    PhysAsset->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, PhysAsset, *PackageFileName, SaveArgs);

    return UCLI_OK(PhysAsset->GetPathName());
}

bool UUCLIPhysicsLibrary::AddPhysicsBody(const FString& PhysicsAssetPath, const FString& BoneName, const FString& ShapeType)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    FName BoneFName(*BoneName);

    // Check if body already exists for this bone
    if (FindBodySetupByBoneName(PhysAsset, BoneFName))
    {
        return UCLI_BOOL_FAIL("Body already exists for bone: %s", *BoneName)
            .Hint("Use SetPhysicsBodyShape to modify existing body shape, or RemovePhysicsBody first");
    }

    USkeletalBodySetup* BodySetup = NewObject<USkeletalBodySetup>(PhysAsset, BoneFName);
    BodySetup->BoneName = BoneFName;

    AddShapeToBodySetup(BodySetup, ShapeType);

    PhysAsset->SkeletalBodySetups.Add(BodySetup);
    PhysAsset->UpdateBoundsBodiesArray();
    PhysAsset->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLIPhysicsLibrary::RemovePhysicsBody(const FString& PhysicsAssetPath, const FString& BoneName)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    FName BoneFName(*BoneName);
    int32 FoundIdx = INDEX_NONE;

    for (int32 i = 0; i < PhysAsset->SkeletalBodySetups.Num(); ++i)
    {
        if (PhysAsset->SkeletalBodySetups[i] && PhysAsset->SkeletalBodySetups[i]->BoneName == BoneFName)
        {
            FoundIdx = i;
            break;
        }
    }

    if (FoundIdx == INDEX_NONE)
    {
        return UCLI_BOOL_FAIL("No body found for bone: %s", *BoneName)
            .Hint("Use DescribeObject on the PhysicsAsset to see existing bodies and bone names");
    }

    PhysAsset->SkeletalBodySetups.RemoveAt(FoundIdx);
    PhysAsset->UpdateBoundsBodiesArray();
    PhysAsset->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLIPhysicsLibrary::SetPhysicsBodyShape(const FString& PhysicsAssetPath, const FString& BoneName, const FString& ShapeType, float ScaleX, float ScaleY, float ScaleZ)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    UBodySetup* BodySetup = FindBodySetupByBoneName(PhysAsset, FName(*BoneName));
    if (!BodySetup)
    {
        return UCLI_BOOL_FAIL("No body found for bone: %s", *BoneName)
            .Hint("Use AddPhysicsBody to create a body for this bone first");
    }

    AddShapeToBodySetup(BodySetup, ShapeType, FVector(ScaleX, ScaleY, ScaleZ));

    PhysAsset->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIPhysicsLibrary::SetPhysicsBodyMass(const FString& PhysicsAssetPath, const FString& BoneName, float Mass)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    UBodySetup* BodySetup = FindBodySetupByBoneName(PhysAsset, FName(*BoneName));
    if (!BodySetup)
    {
        return UCLI_BOOL_FAIL("No body found for bone: %s", *BoneName)
            .Hint("Use AddPhysicsBody to create a body for this bone first");
    }

    BodySetup->DefaultInstance.bOverrideMass = true;
    BodySetup->DefaultInstance.SetMassOverride(Mass);

    PhysAsset->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIPhysicsLibrary::SetPhysicsBodyCollisionProfile(const FString& PhysicsAssetPath, const FString& BoneName, const FString& ProfileName)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    UBodySetup* BodySetup = FindBodySetupByBoneName(PhysAsset, FName(*BoneName));
    if (!BodySetup)
    {
        return UCLI_BOOL_FAIL("No body found for bone: %s", *BoneName)
            .Hint("Use AddPhysicsBody to create a body for this bone first");
    }

    BodySetup->DefaultInstance.SetCollisionProfileName(FName(*ProfileName));

    PhysAsset->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIPhysicsLibrary::WeldBodies(const FString& PhysicsAssetPath, const FString& BoneName1, const FString& BoneName2)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    UBodySetup* Body1 = FindBodySetupByBoneName(PhysAsset, FName(*BoneName1));
    UBodySetup* Body2 = FindBodySetupByBoneName(PhysAsset, FName(*BoneName2));

    if (!Body1)
    {
        return UCLI_BOOL_FAIL("No body found for bone: %s", *BoneName1)
            .Hint("Use AddPhysicsBody to create a body for this bone first");
    }
    if (!Body2)
    {
        return UCLI_BOOL_FAIL("No body found for bone: %s", *BoneName2)
            .Hint("Use AddPhysicsBody to create a body for this bone first");
    }

    // Set Body2 to be welded to Body1
    Body2->DefaultInstance.SetInstanceSimulatePhysics(false);
    Body2->DefaultInstance.bAutoWeld = true;

    // Copy Body2's collision geometry into Body1
    for (const FKSphereElem& Elem : Body2->AggGeom.SphereElems)
    {
        Body1->AggGeom.SphereElems.Add(Elem);
    }
    for (const FKBoxElem& Elem : Body2->AggGeom.BoxElems)
    {
        Body1->AggGeom.BoxElems.Add(Elem);
    }
    for (const FKSphylElem& Elem : Body2->AggGeom.SphylElems)
    {
        Body1->AggGeom.SphylElems.Add(Elem);
    }

    PhysAsset->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIPhysicsLibrary::UnweldBodies(const FString& PhysicsAssetPath, const FString& BoneName1, const FString& BoneName2)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    UBodySetup* Body2 = FindBodySetupByBoneName(PhysAsset, FName(*BoneName2));
    if (!Body2)
    {
        return UCLI_BOOL_FAIL("No body found for bone: %s", *BoneName2)
            .Hint("Use AddPhysicsBody to create a body for this bone first");
    }

    // Restore Body2 to simulate independently
    Body2->DefaultInstance.SetInstanceSimulatePhysics(true);
    Body2->DefaultInstance.bAutoWeld = false;

    PhysAsset->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIPhysicsLibrary::CreateConstraint(const FString& PhysicsAssetPath, const FString& BoneName1, const FString& BoneName2)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    // Verify both bodies exist
    if (!FindBodySetupByBoneName(PhysAsset, FName(*BoneName1)))
    {
        return UCLI_BOOL_FAIL("No body found for bone: %s", *BoneName1)
            .Hint("Use AddPhysicsBody to create a body for this bone first");
    }
    if (!FindBodySetupByBoneName(PhysAsset, FName(*BoneName2)))
    {
        return UCLI_BOOL_FAIL("No body found for bone: %s", *BoneName2)
            .Hint("Use AddPhysicsBody to create a body for this bone first");
    }

    // Create a new constraint template
    FName ConstraintName(*FString::Printf(TEXT("%s_%s"), *BoneName1, *BoneName2));
    UPhysicsConstraintTemplate* ConstraintTemplate = NewObject<UPhysicsConstraintTemplate>(PhysAsset, ConstraintName);
    ConstraintTemplate->DefaultInstance.ConstraintBone1 = FName(*BoneName1);
    ConstraintTemplate->DefaultInstance.ConstraintBone2 = FName(*BoneName2);

    PhysAsset->ConstraintSetup.Add(ConstraintTemplate);
    PhysAsset->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLIPhysicsLibrary::DeleteConstraint(const FString& PhysicsAssetPath, const FString& BoneName1, const FString& BoneName2)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    FName Bone1(*BoneName1);
    FName Bone2(*BoneName2);
    int32 FoundIdx = INDEX_NONE;

    for (int32 i = 0; i < PhysAsset->ConstraintSetup.Num(); ++i)
    {
        UPhysicsConstraintTemplate* CT = PhysAsset->ConstraintSetup[i];
        if (CT &&
            ((CT->DefaultInstance.ConstraintBone1 == Bone1 && CT->DefaultInstance.ConstraintBone2 == Bone2) ||
             (CT->DefaultInstance.ConstraintBone1 == Bone2 && CT->DefaultInstance.ConstraintBone2 == Bone1)))
        {
            FoundIdx = i;
            break;
        }
    }

    if (FoundIdx == INDEX_NONE)
    {
        return UCLI_BOOL_FAIL("No constraint found between %s and %s", *BoneName1, *BoneName2)
            .Hint("Use CreateConstraint to create a constraint between these bones first");
    }

    PhysAsset->ConstraintSetup.RemoveAt(FoundIdx);
    PhysAsset->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

FString UUCLIPhysicsLibrary::CreatePhysicalMaterial(const FString& PackagePath, const FString& Name, float Friction, float Restitution, float Density)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package: %s", *FullPath)
            .Hint("Ensure PackagePath starts with /Game/ and Name contains no special characters");
    }

    UPhysicalMaterial* PhysMat = NewObject<UPhysicalMaterial>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!PhysMat)
    {
        return UCLI_FAIL("Failed to create physical material: %s", *Name)
            .Hint("Use FindAssets with ClassFilter=PhysicalMaterial to check for existing assets");
    }

    PhysMat->Friction = Friction;
    PhysMat->Restitution = Restitution;
    PhysMat->Density = Density;

    FAssetRegistryModule::AssetCreated(PhysMat);
    PhysMat->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, PhysMat, *PackageFileName, SaveArgs);

    return UCLI_OK(PhysMat->GetPathName());
}

bool UUCLIPhysicsLibrary::RegeneratePhysicsAsset(const FString& PhysicsAssetPath, const FString& SkeletalMeshPath)
{
    UPhysicsAsset* PhysAsset = LoadObject<UPhysicsAsset>(nullptr, *PhysicsAssetPath);
    if (!PhysAsset)
    {
        return UCLI_BOOL_FAIL("Could not load physics asset: %s", *PhysicsAssetPath)
            .Hint("Use FindAssets with ClassFilter=PhysicsAsset to find valid physics asset paths");
    }

    USkeletalMesh* SkelMesh = LoadObject<USkeletalMesh>(nullptr, *SkeletalMeshPath);
    if (!SkelMesh)
    {
        return UCLI_BOOL_FAIL("Could not load skeletal mesh: %s", *SkeletalMeshPath)
            .Hint("Use FindAssets with ClassFilter=SkeletalMesh to find valid skeletal mesh paths");
    }

    // Clear existing bodies and constraints
    PhysAsset->SkeletalBodySetups.Empty();
    PhysAsset->ConstraintSetup.Empty();

    // Regenerate bodies from the skeleton
    const FReferenceSkeleton& RefSkeleton = SkelMesh->GetRefSkeleton();
    for (int32 BoneIdx = 0; BoneIdx < RefSkeleton.GetNum(); ++BoneIdx)
    {
        FName BoneName = RefSkeleton.GetBoneName(BoneIdx);

        USkeletalBodySetup* BodySetup = NewObject<USkeletalBodySetup>(PhysAsset, BoneName);
        BodySetup->BoneName = BoneName;

        // Add a default capsule primitive
        FKSphylElem CapsuleElem;
        CapsuleElem.Radius = 5.0f;
        CapsuleElem.Length = 10.0f;
        BodySetup->AggGeom.SphylElems.Add(CapsuleElem);

        PhysAsset->SkeletalBodySetups.Add(BodySetup);

        // Create constraint to parent bone
        int32 ParentIdx = RefSkeleton.GetParentIndex(BoneIdx);
        if (ParentIdx != INDEX_NONE)
        {
            FName ParentBoneName = RefSkeleton.GetBoneName(ParentIdx);
            FName ConstraintName(*FString::Printf(TEXT("%s_%s"), *BoneName.ToString(), *ParentBoneName.ToString()));

            UPhysicsConstraintTemplate* ConstraintTemplate = NewObject<UPhysicsConstraintTemplate>(PhysAsset, ConstraintName);
            ConstraintTemplate->DefaultInstance.ConstraintBone1 = BoneName;
            ConstraintTemplate->DefaultInstance.ConstraintBone2 = ParentBoneName;

            PhysAsset->ConstraintSetup.Add(ConstraintTemplate);
        }
    }

    PhysAsset->UpdateBoundsBodiesArray();
    PhysAsset->MarkPackageDirty();

    return UCLI_BOOL_OK();
}
