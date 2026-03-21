#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIAILibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIAILibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a Behavior Tree asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateBehaviorTree(const FString& PackagePath, const FString& Name);

    /** Add a task node to a Behavior Tree. Returns node index as string. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddBTTask(const FString& BehaviorTreePath, const FString& TaskClass, int32 ParentNodeIndex);

    /** Add a decorator to a Behavior Tree node. Returns node index as string. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddBTDecorator(const FString& BehaviorTreePath, const FString& DecoratorClass, int32 ParentNodeIndex);

    /** Add a service to a Behavior Tree node. Returns node index as string. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddBTService(const FString& BehaviorTreePath, const FString& ServiceClass, int32 ParentNodeIndex);

    /** Create a Blackboard Data asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateBlackboard(const FString& PackagePath, const FString& Name);

    /** Add a key to a Blackboard asset. KeyType: Bool, Int, Float, String, Name, Vector, Rotator, Enum, Object, Class. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddBlackboardKey(const FString& BlackboardPath, const FString& KeyName, const FString& KeyType);

    /** Set the Blackboard asset reference on a Behavior Tree. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetBehaviorTreeBlackboard(const FString& BehaviorTreePath, const FString& BlackboardPath);

    /** Create an Environment Query System (EQS) query asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateEQSQuery(const FString& PackagePath, const FString& Name);
};
