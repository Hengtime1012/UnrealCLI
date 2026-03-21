#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIPhysicsLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIPhysicsLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a physics asset for a skeletal mesh. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreatePhysicsAsset(const FString& SkeletalMeshPath, const FString& PackagePath, const FString& Name);

    /** Add a physics body to a specific bone. ShapeType: Sphere, Capsule, or Box. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddPhysicsBody(const FString& PhysicsAssetPath, const FString& BoneName, const FString& ShapeType);

    /** Remove a physics body from a bone. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemovePhysicsBody(const FString& PhysicsAssetPath, const FString& BoneName);

    /** Change body shape type and scale. ShapeType: Sphere, Capsule, or Box. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPhysicsBodyShape(const FString& PhysicsAssetPath, const FString& BoneName, const FString& ShapeType, float ScaleX, float ScaleY, float ScaleZ);

    /** Set mass override on a body. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPhysicsBodyMass(const FString& PhysicsAssetPath, const FString& BoneName, float Mass);

    /** Set collision profile name on a body. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetPhysicsBodyCollisionProfile(const FString& PhysicsAssetPath, const FString& BoneName, const FString& ProfileName);

    /** Weld two bodies together. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool WeldBodies(const FString& PhysicsAssetPath, const FString& BoneName1, const FString& BoneName2);

    /** Separate welded bodies. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool UnweldBodies(const FString& PhysicsAssetPath, const FString& BoneName1, const FString& BoneName2);

    /** Add a constraint between two bones. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool CreateConstraint(const FString& PhysicsAssetPath, const FString& BoneName1, const FString& BoneName2);

    /** Remove a constraint between two bones. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool DeleteConstraint(const FString& PhysicsAssetPath, const FString& BoneName1, const FString& BoneName2);

    /** Create a physical material asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreatePhysicalMaterial(const FString& PackagePath, const FString& Name, float Friction, float Restitution, float Density);

    /** Auto-regenerate physics asset from mesh geometry. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RegeneratePhysicsAsset(const FString& PhysicsAssetPath, const FString& SkeletalMeshPath);
};
