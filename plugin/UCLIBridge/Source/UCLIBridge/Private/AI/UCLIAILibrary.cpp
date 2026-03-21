#include "AI/UCLIAILibrary.h"
#include "UCLIResponse.h"

#include "BehaviorTree/BehaviorTree.h"
#include "BehaviorTree/BlackboardData.h"
#include "BehaviorTree/BTCompositeNode.h"
#include "BehaviorTree/BTTaskNode.h"
#include "BehaviorTree/BTDecorator.h"
#include "BehaviorTree/BTService.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_Bool.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_Float.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_Int.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_String.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_Vector.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_Object.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_Rotator.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_Name.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_Enum.h"
#include "BehaviorTree/Blackboard/BlackboardKeyType_Class.h"
#include "EnvironmentQuery/EnvQuery.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"

FString UUCLIAILibrary::CreateBehaviorTree(const FString& PackagePath, const FString& Name)
{
    FAssetToolsModule& AssetToolsModule = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools");
    IAssetTools& AssetTools = AssetToolsModule.Get();

    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* BTFactory = nullptr;
    for (UFactory* Factory : Factories)
    {
        if (Factory && Factory->GetSupportedClass() == UBehaviorTree::StaticClass())
        {
            BTFactory = Factory;
            break;
        }
    }

    if (!BTFactory)
    {
        return UCLI_FAIL("Could not find BehaviorTree factory")
            .Hint("Ensure the AIModule plugin is enabled in your project");
    }

    UObject* NewAsset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), UBehaviorTree::StaticClass(), BTFactory);
    if (!NewAsset)
    {
        return UCLI_FAIL("Failed to create BehaviorTree %s", *Name)
            .Hint("Check that PackagePath is valid (e.g. /Game/AI)");
    }

    NewAsset->MarkPackageDirty();
    return UCLI_OK(NewAsset->GetPathName());
}

FString UUCLIAILibrary::AddBTTask(const FString& BehaviorTreePath, const FString& TaskClass, int32 ParentNodeIndex)
{
    UBehaviorTree* BT = LoadObject<UBehaviorTree>(nullptr, *BehaviorTreePath);
    if (!BT)
    {
        return UCLI_FAIL("Could not load BehaviorTree %s", *BehaviorTreePath)
            .Hint("Use FindAssets with ClassFilter=BehaviorTree to find valid paths");
    }

    // Find the task class by name
    UClass* FoundClass = FindObject<UClass>(nullptr, *TaskClass);
    if (!FoundClass)
    {
        // Try with full path prefix
        FString FullClassName = FString::Printf(TEXT("/Script/AIModule.%s"), *TaskClass);
        FoundClass = FindObject<UClass>(nullptr, *FullClassName);
    }
    if (!FoundClass)
    {
        // Try loading by path
        FoundClass = LoadClass<UBTTaskNode>(nullptr, *TaskClass);
    }
    if (!FoundClass || !FoundClass->IsChildOf(UBTTaskNode::StaticClass()))
    {
        return UCLI_FAIL("Could not find BTTask class %s", *TaskClass)
            .Hint("Use a built-in task class like BTTask_MoveTo, BTTask_Wait, or a full path like /Script/AIModule.BTTask_MoveTo");
    }

    // Ensure root node exists
    if (!BT->RootNode)
    {
        return UCLI_FAIL("BehaviorTree %s has no root node", *BehaviorTreePath)
            .Hint("Open the BehaviorTree in the editor and add a root composite node first");
    }

    // Find parent composite node
    UBTCompositeNode* ParentNode = BT->RootNode;
    if (ParentNodeIndex > 0)
    {
        // Walk through composite nodes to find the one at the given index
        TArray<UBTCompositeNode*> CompositeNodes;
        TArray<UBTCompositeNode*> Stack;
        Stack.Push(BT->RootNode);
        while (Stack.Num() > 0)
        {
            UBTCompositeNode* Current = Stack.Pop();
            CompositeNodes.Add(Current);
            for (int32 i = 0; i < Current->Children.Num(); ++i)
            {
                if (Current->Children[i].ChildComposite)
                {
                    Stack.Push(Current->Children[i].ChildComposite);
                }
            }
        }
        if (ParentNodeIndex < CompositeNodes.Num())
        {
            ParentNode = CompositeNodes[ParentNodeIndex];
        }
    }

    UBTTaskNode* NewTask = NewObject<UBTTaskNode>(ParentNode, FoundClass);
    if (!NewTask)
    {
        return UCLI_FAIL("Failed to create BTTask %s", *TaskClass)
            .Hint("The task class may not be instantiable");
    }

    FBTCompositeChild& NewChild = ParentNode->Children.AddDefaulted_GetRef();
    NewChild.ChildTask = NewTask;
    NewTask->InitializeNode(ParentNode, ParentNode->GetExecutionIndex() + ParentNode->Children.Num(), 0, ParentNode->GetTreeDepth() + 1);

    BT->MarkPackageDirty();

    int32 NodeIndex = ParentNode->Children.Num() - 1;
    return UCLI_OK(FString::FromInt(NodeIndex));
}

FString UUCLIAILibrary::AddBTDecorator(const FString& BehaviorTreePath, const FString& DecoratorClass, int32 ParentNodeIndex)
{
    // In UE 5.7, Decorators are stored per-child (on FBTCompositeChild) rather than per-node.
    // This function needs to be updated to target a specific child index.
    UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: AddBTDecorator is not yet supported in UE 5.7 due to API changes. Decorators are now per-child on FBTCompositeChild."));
    return UCLI_FAIL("AddBTDecorator is not yet supported in UE 5.7 due to API changes")
        .Hint("Decorators are now per-child on FBTCompositeChild in UE 5.7");
}

FString UUCLIAILibrary::AddBTService(const FString& BehaviorTreePath, const FString& ServiceClass, int32 ParentNodeIndex)
{
    // TODO: Services access pattern may have changed in UE 5.7.
    // Stubbed for now to avoid compile errors until the correct API is confirmed.
    UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: AddBTService is not yet supported in UE 5.7 due to API changes."));
    return UCLI_FAIL("AddBTService is not yet supported in UE 5.7 due to API changes")
        .Hint("Services API may have changed in UE 5.7; check engine source for current patterns");
}

FString UUCLIAILibrary::CreateBlackboard(const FString& PackagePath, const FString& Name)
{
    FAssetToolsModule& AssetToolsModule = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools");
    IAssetTools& AssetTools = AssetToolsModule.Get();

    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* BBFactory = nullptr;
    for (UFactory* Factory : Factories)
    {
        if (Factory && Factory->GetSupportedClass() == UBlackboardData::StaticClass())
        {
            BBFactory = Factory;
            break;
        }
    }

    if (!BBFactory)
    {
        return UCLI_FAIL("Could not find BlackboardData factory")
            .Hint("Ensure the AIModule plugin is enabled in your project");
    }

    UObject* NewAsset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), UBlackboardData::StaticClass(), BBFactory);
    if (!NewAsset)
    {
        return UCLI_FAIL("Failed to create BlackboardData %s", *Name)
            .Hint("Check that PackagePath is valid (e.g. /Game/AI)");
    }

    NewAsset->MarkPackageDirty();
    return UCLI_OK(NewAsset->GetPathName());
}

bool UUCLIAILibrary::AddBlackboardKey(const FString& BlackboardPath, const FString& KeyName, const FString& KeyType)
{
    UBlackboardData* BB = LoadObject<UBlackboardData>(nullptr, *BlackboardPath);
    if (!BB)
    {
        return UCLI_BOOL_FAIL("Could not load BlackboardData %s", *BlackboardPath)
            .Hint("Use FindAssets with ClassFilter=BlackboardData to find valid paths");
    }

    // Check if key already exists
    for (const FBlackboardEntry& Entry : BB->Keys)
    {
        if (Entry.EntryName == FName(*KeyName))
        {
            return UCLI_BOOL_FAIL("Blackboard key %s already exists in %s", *KeyName, *BlackboardPath)
                .Hint("Choose a different key name or remove the existing key first");
        }
    }

    // Determine key type class
    TSubclassOf<UBlackboardKeyType> KeyTypeClass = nullptr;

    if (KeyType.Equals(TEXT("Bool"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_Bool::StaticClass();
    else if (KeyType.Equals(TEXT("Int"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_Int::StaticClass();
    else if (KeyType.Equals(TEXT("Float"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_Float::StaticClass();
    else if (KeyType.Equals(TEXT("String"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_String::StaticClass();
    else if (KeyType.Equals(TEXT("Name"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_Name::StaticClass();
    else if (KeyType.Equals(TEXT("Vector"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_Vector::StaticClass();
    else if (KeyType.Equals(TEXT("Rotator"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_Rotator::StaticClass();
    else if (KeyType.Equals(TEXT("Enum"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_Enum::StaticClass();
    else if (KeyType.Equals(TEXT("Object"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_Object::StaticClass();
    else if (KeyType.Equals(TEXT("Class"), ESearchCase::IgnoreCase))
        KeyTypeClass = UBlackboardKeyType_Class::StaticClass();
    else
    {
        return UCLI_BOOL_FAIL("Unknown blackboard key type %s", *KeyType)
            .Hint("Valid blackboard key types: Bool, Int, Float, String, Name, Vector, Rotator, Enum, Object, Class");
    }

    FBlackboardEntry NewEntry;
    NewEntry.EntryName = FName(*KeyName);
    NewEntry.KeyType = NewObject<UBlackboardKeyType>(BB, KeyTypeClass);

    BB->Keys.Add(NewEntry);
    BB->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLIAILibrary::SetBehaviorTreeBlackboard(const FString& BehaviorTreePath, const FString& BlackboardPath)
{
    UBehaviorTree* BT = LoadObject<UBehaviorTree>(nullptr, *BehaviorTreePath);
    if (!BT)
    {
        return UCLI_BOOL_FAIL("Could not load BehaviorTree %s", *BehaviorTreePath)
            .Hint("Use FindAssets with ClassFilter=BehaviorTree to find valid paths");
    }

    UBlackboardData* BB = LoadObject<UBlackboardData>(nullptr, *BlackboardPath);
    if (!BB)
    {
        return UCLI_BOOL_FAIL("Could not load BlackboardData %s", *BlackboardPath)
            .Hint("Create a Blackboard first, then link it to the BehaviorTree with SetBehaviorTreeBlackboard");
    }

    BT->BlackboardAsset = BB;
    BT->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

FString UUCLIAILibrary::CreateEQSQuery(const FString& PackagePath, const FString& Name)
{
    FAssetToolsModule& AssetToolsModule = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools");
    IAssetTools& AssetTools = AssetToolsModule.Get();

    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* EQSFactory = nullptr;
    for (UFactory* Factory : Factories)
    {
        if (Factory && Factory->GetSupportedClass() == UEnvQuery::StaticClass())
        {
            EQSFactory = Factory;
            break;
        }
    }

    if (!EQSFactory)
    {
        return UCLI_FAIL("Could not find EnvQuery factory")
            .Hint("Ensure the AIModule plugin is enabled in your project");
    }

    UObject* NewAsset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), UEnvQuery::StaticClass(), EQSFactory);
    if (!NewAsset)
    {
        return UCLI_FAIL("Failed to create EQS query %s", *Name)
            .Hint("Check that PackagePath is valid (e.g. /Game/AI)");
    }

    NewAsset->MarkPackageDirty();
    return UCLI_OK(NewAsset->GetPathName());
}
