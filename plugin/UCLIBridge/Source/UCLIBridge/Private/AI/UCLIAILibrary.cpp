#include "AI/UCLIAILibrary.h"
#include "UCLIResponse.h"

#include "BehaviorTree/BehaviorTree.h"
#include "BehaviorTree/BlackboardData.h"
#include "BehaviorTree/BTCompositeNode.h"
#include "BehaviorTree/BTTaskNode.h"
#include "BehaviorTree/BTDecorator.h"
#include "BehaviorTree/BTService.h"
#include "BehaviorTree/Composites/BTComposite_Selector.h"
#include "BehaviorTree/Composites/BTComposite_Sequence.h"
#include "BehaviorTree/Composites/BTComposite_SimpleParallel.h"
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

    // Create a default root node (Selector) so AddBTTask/AddBTCompositeNode work immediately
    UBehaviorTree* BT = Cast<UBehaviorTree>(NewAsset);
    if (BT)
    {
        UBTCompositeNode* RootNode = NewObject<UBTCompositeNode>(BT, UBTComposite_Selector::StaticClass());
        RootNode->InitializeNode(nullptr, 0, 0, 0);
        BT->RootNode = RootNode;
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

FString UUCLIAILibrary::AddBTDecorator(const FString& BehaviorTreePath, const FString& DecoratorClass, int32 ParentNodeIndex, int32 ChildIndex)
{
    UBehaviorTree* BT = LoadObject<UBehaviorTree>(nullptr, *BehaviorTreePath);
    if (!BT)
    {
        return UCLI_FAIL("Could not load BehaviorTree %s", *BehaviorTreePath)
            .Hint("Use FindAssets with ClassFilter=BehaviorTree to find valid paths");
    }

    if (!BT->RootNode)
    {
        return UCLI_FAIL("BehaviorTree %s has no root node", *BehaviorTreePath)
            .Hint("Open the BehaviorTree in the editor and add a root composite node first");
    }

    // Find the decorator class by name
    UClass* FoundClass = FindObject<UClass>(nullptr, *DecoratorClass);
    if (!FoundClass)
    {
        FString FullClassName = FString::Printf(TEXT("/Script/AIModule.%s"), *DecoratorClass);
        FoundClass = FindObject<UClass>(nullptr, *FullClassName);
    }
    if (!FoundClass)
    {
        FoundClass = LoadClass<UBTDecorator>(nullptr, *DecoratorClass);
    }
    if (!FoundClass || !FoundClass->IsChildOf(UBTDecorator::StaticClass()))
    {
        return UCLI_FAIL("Could not find BTDecorator class %s", *DecoratorClass)
            .Hint("Use a built-in decorator class like BTDecorator_Blackboard, BTDecorator_ConeCheck, BTDecorator_Cooldown, or a full path like /Script/AIModule.BTDecorator_Blackboard");
    }

    // Find parent composite node by index
    UBTCompositeNode* ParentNode = BT->RootNode;
    if (ParentNodeIndex > 0)
    {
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
        if (ParentNodeIndex >= CompositeNodes.Num())
        {
            return UCLI_FAIL("ParentNodeIndex %d is out of range (tree has %d composite nodes)", ParentNodeIndex, CompositeNodes.Num())
                .Hint("Use ListBTNodes to see all nodes and their indices");
        }
        ParentNode = CompositeNodes[ParentNodeIndex];
    }

    // Validate child index
    if (ChildIndex < 0 || ChildIndex >= ParentNode->Children.Num())
    {
        return UCLI_FAIL("ChildIndex %d is out of range (parent node has %d children)", ChildIndex, ParentNode->Children.Num())
            .Hint("Add a task or composite child first with AddBTTask or AddBTCompositeNode, then add decorators to it");
    }

    // Create the decorator and add it to the child's Decorators array
    UBTDecorator* NewDecorator = NewObject<UBTDecorator>(ParentNode, FoundClass);
    if (!NewDecorator)
    {
        return UCLI_FAIL("Failed to create BTDecorator %s", *DecoratorClass)
            .Hint("The decorator class may not be instantiable");
    }

    NewDecorator->InitializeNode(ParentNode, ParentNode->GetExecutionIndex() + ParentNode->Children.Num(), 0, ParentNode->GetTreeDepth() + 1);
    ParentNode->Children[ChildIndex].Decorators.Add(NewDecorator);

    BT->MarkPackageDirty();

    int32 DecoratorIndex = ParentNode->Children[ChildIndex].Decorators.Num() - 1;
    return UCLI_OK(FString::FromInt(DecoratorIndex));
}

FString UUCLIAILibrary::AddBTService(const FString& BehaviorTreePath, const FString& ServiceClass, int32 ParentNodeIndex)
{
    UBehaviorTree* BT = LoadObject<UBehaviorTree>(nullptr, *BehaviorTreePath);
    if (!BT)
    {
        return UCLI_FAIL("Could not load BehaviorTree %s", *BehaviorTreePath)
            .Hint("Use FindAssets with ClassFilter=BehaviorTree to find valid paths");
    }

    if (!BT->RootNode)
    {
        return UCLI_FAIL("BehaviorTree %s has no root node", *BehaviorTreePath)
            .Hint("Open the BehaviorTree in the editor and add a root composite node first");
    }

    // Find the service class by name
    UClass* FoundClass = FindObject<UClass>(nullptr, *ServiceClass);
    if (!FoundClass)
    {
        FString FullClassName = FString::Printf(TEXT("/Script/AIModule.%s"), *ServiceClass);
        FoundClass = FindObject<UClass>(nullptr, *FullClassName);
    }
    if (!FoundClass)
    {
        FoundClass = LoadClass<UBTService>(nullptr, *ServiceClass);
    }
    if (!FoundClass || !FoundClass->IsChildOf(UBTService::StaticClass()))
    {
        return UCLI_FAIL("Could not find BTService class %s", *ServiceClass)
            .Hint("Use a built-in service class like BTService_DefaultFocus, BTService_RunEQS, BTService_BlueprintBase, or a full path like /Script/AIModule.BTService_DefaultFocus");
    }

    // Find parent composite node by index
    UBTCompositeNode* ParentNode = BT->RootNode;
    if (ParentNodeIndex > 0)
    {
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
        if (ParentNodeIndex >= CompositeNodes.Num())
        {
            return UCLI_FAIL("ParentNodeIndex %d is out of range (tree has %d composite nodes)", ParentNodeIndex, CompositeNodes.Num())
                .Hint("Use ListBTNodes to see all nodes and their indices");
        }
        ParentNode = CompositeNodes[ParentNodeIndex];
    }

    // Create the service and add it to the composite node's Services array
    UBTService* NewService = NewObject<UBTService>(ParentNode, FoundClass);
    if (!NewService)
    {
        return UCLI_FAIL("Failed to create BTService %s", *ServiceClass)
            .Hint("The service class may not be instantiable");
    }

    NewService->InitializeNode(ParentNode, ParentNode->GetExecutionIndex() + ParentNode->Children.Num(), 0, ParentNode->GetTreeDepth() + 1);
    ParentNode->Services.Add(NewService);

    BT->MarkPackageDirty();

    int32 ServiceIndex = ParentNode->Services.Num() - 1;
    return UCLI_OK(FString::FromInt(ServiceIndex));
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

FString UUCLIAILibrary::AddBTCompositeNode(const FString& BehaviorTreePath, const FString& CompositeClass, int32 ParentNodeIndex)
{
    UBehaviorTree* BT = LoadObject<UBehaviorTree>(nullptr, *BehaviorTreePath);
    if (!BT)
    {
        return UCLI_FAIL("Could not load BehaviorTree %s", *BehaviorTreePath)
            .Hint("Use FindAssets with ClassFilter=BehaviorTree to find valid paths");
    }

    // Determine composite class
    UClass* FoundClass = nullptr;
    if (CompositeClass.Equals(TEXT("BTComposite_Selector"), ESearchCase::IgnoreCase) || CompositeClass.Equals(TEXT("Selector"), ESearchCase::IgnoreCase))
    {
        FoundClass = UBTComposite_Selector::StaticClass();
    }
    else if (CompositeClass.Equals(TEXT("BTComposite_Sequence"), ESearchCase::IgnoreCase) || CompositeClass.Equals(TEXT("Sequence"), ESearchCase::IgnoreCase))
    {
        FoundClass = UBTComposite_Sequence::StaticClass();
    }
    else if (CompositeClass.Equals(TEXT("BTComposite_SimpleParallel"), ESearchCase::IgnoreCase) || CompositeClass.Equals(TEXT("SimpleParallel"), ESearchCase::IgnoreCase))
    {
        FoundClass = UBTComposite_SimpleParallel::StaticClass();
    }
    else
    {
        // Try generic class lookup
        FoundClass = FindObject<UClass>(nullptr, *CompositeClass);
        if (!FoundClass)
        {
            FString FullClassName = FString::Printf(TEXT("/Script/AIModule.%s"), *CompositeClass);
            FoundClass = FindObject<UClass>(nullptr, *FullClassName);
        }
        if (!FoundClass)
        {
            FoundClass = LoadClass<UBTCompositeNode>(nullptr, *CompositeClass);
        }
    }

    if (!FoundClass || !FoundClass->IsChildOf(UBTCompositeNode::StaticClass()))
    {
        return UCLI_FAIL("Could not find BTComposite class %s", *CompositeClass)
            .Hint("Use one of: Selector, Sequence, SimpleParallel, BTComposite_Selector, BTComposite_Sequence, BTComposite_SimpleParallel");
    }

    // If no root node exists, create this composite as the root
    if (!BT->RootNode)
    {
        UBTCompositeNode* NewRoot = NewObject<UBTCompositeNode>(BT, FoundClass);
        if (!NewRoot)
        {
            return UCLI_FAIL("Failed to create BTComposite %s as root node", *CompositeClass)
                .Hint("The composite class may not be instantiable");
        }
        NewRoot->InitializeNode(nullptr, 0, 0, 0);
        BT->RootNode = NewRoot;
        BT->MarkPackageDirty();
        return UCLI_OK(TEXT("root"));
    }

    // Find parent composite node by index
    UBTCompositeNode* ParentNode = BT->RootNode;
    if (ParentNodeIndex > 0)
    {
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
        if (ParentNodeIndex >= CompositeNodes.Num())
        {
            return UCLI_FAIL("ParentNodeIndex %d is out of range (tree has %d composite nodes)", ParentNodeIndex, CompositeNodes.Num())
                .Hint("Use ListBTNodes to see all nodes and their indices");
        }
        ParentNode = CompositeNodes[ParentNodeIndex];
    }

    // Create the new composite node
    UBTCompositeNode* NewComposite = NewObject<UBTCompositeNode>(ParentNode, FoundClass);
    if (!NewComposite)
    {
        return UCLI_FAIL("Failed to create BTComposite %s", *CompositeClass)
            .Hint("The composite class may not be instantiable");
    }

    NewComposite->InitializeNode(ParentNode, ParentNode->GetExecutionIndex() + ParentNode->Children.Num(), 0, ParentNode->GetTreeDepth() + 1);

    // Add as a child of the parent composite
    FBTCompositeChild& NewChild = ParentNode->Children.AddDefaulted_GetRef();
    NewChild.ChildComposite = NewComposite;

    BT->MarkPackageDirty();

    int32 NodeIndex = ParentNode->Children.Num() - 1;
    return UCLI_OK(FString::FromInt(NodeIndex));
}

FString UUCLIAILibrary::ListBTNodes(const FString& BehaviorTreePath)
{
    UBehaviorTree* BT = LoadObject<UBehaviorTree>(nullptr, *BehaviorTreePath);
    if (!BT)
    {
        return UCLI_FAIL("Could not load BehaviorTree %s", *BehaviorTreePath)
            .Hint("Use FindAssets with ClassFilter=BehaviorTree to find valid paths");
    }

    if (!BT->RootNode)
    {
        return UCLI_OK(TEXT("[]"));
    }

    // Build a JSON array of all nodes
    TArray<TSharedPtr<FJsonValue>> NodesArray;

    // BFS traversal with composite index tracking
    struct FNodeEntry
    {
        UBTCompositeNode* Composite;
        int32 CompositeIndex;
    };

    TArray<FNodeEntry> Queue;
    int32 CompositeCounter = 0;
    Queue.Add({BT->RootNode, CompositeCounter++});

    while (Queue.Num() > 0)
    {
        FNodeEntry Entry = Queue[0];
        Queue.RemoveAt(0);

        // Add composite node info
        TSharedPtr<FJsonObject> NodeObj = MakeShared<FJsonObject>();
        NodeObj->SetNumberField(TEXT("compositeIndex"), Entry.CompositeIndex);
        NodeObj->SetStringField(TEXT("type"), TEXT("Composite"));
        NodeObj->SetStringField(TEXT("class"), Entry.Composite->GetClass()->GetName());
        NodeObj->SetNumberField(TEXT("childCount"), Entry.Composite->Children.Num());

        // List services on this composite
        if (Entry.Composite->Services.Num() > 0)
        {
            TArray<TSharedPtr<FJsonValue>> ServicesArr;
            for (int32 s = 0; s < Entry.Composite->Services.Num(); ++s)
            {
                TSharedPtr<FJsonObject> SvcObj = MakeShared<FJsonObject>();
                SvcObj->SetNumberField(TEXT("serviceIndex"), s);
                SvcObj->SetStringField(TEXT("class"), Entry.Composite->Services[s]->GetClass()->GetName());
                ServicesArr.Add(MakeShared<FJsonValueObject>(SvcObj));
            }
            NodeObj->SetArrayField(TEXT("services"), ServicesArr);
        }

        // List children
        TArray<TSharedPtr<FJsonValue>> ChildrenArr;
        for (int32 i = 0; i < Entry.Composite->Children.Num(); ++i)
        {
            const FBTCompositeChild& Child = Entry.Composite->Children[i];
            TSharedPtr<FJsonObject> ChildObj = MakeShared<FJsonObject>();
            ChildObj->SetNumberField(TEXT("childIndex"), i);

            if (Child.ChildComposite)
            {
                int32 NewIdx = CompositeCounter++;
                ChildObj->SetStringField(TEXT("type"), TEXT("Composite"));
                ChildObj->SetStringField(TEXT("class"), Child.ChildComposite->GetClass()->GetName());
                ChildObj->SetNumberField(TEXT("compositeIndex"), NewIdx);
                Queue.Add({Child.ChildComposite, NewIdx});
            }
            else if (Child.ChildTask)
            {
                ChildObj->SetStringField(TEXT("type"), TEXT("Task"));
                ChildObj->SetStringField(TEXT("class"), Child.ChildTask->GetClass()->GetName());
            }

            // List decorators on this child
            if (Child.Decorators.Num() > 0)
            {
                TArray<TSharedPtr<FJsonValue>> DecoratorsArr;
                for (int32 d = 0; d < Child.Decorators.Num(); ++d)
                {
                    TSharedPtr<FJsonObject> DecObj = MakeShared<FJsonObject>();
                    DecObj->SetNumberField(TEXT("decoratorIndex"), d);
                    DecObj->SetStringField(TEXT("class"), Child.Decorators[d]->GetClass()->GetName());
                    DecoratorsArr.Add(MakeShared<FJsonValueObject>(DecObj));
                }
                ChildObj->SetArrayField(TEXT("decorators"), DecoratorsArr);
            }

            ChildrenArr.Add(MakeShared<FJsonValueObject>(ChildObj));
        }
        NodeObj->SetArrayField(TEXT("children"), ChildrenArr);

        NodesArray.Add(MakeShared<FJsonValueObject>(NodeObj));
    }

    // Serialize to JSON string
    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);
    FJsonSerializer::Serialize(NodesArray, Writer);

    return UCLI_OK(Output);
}

FString UUCLIAILibrary::SetBlackboardKeyDefaultValue(const FString& BlackboardPath, const FString& KeyName, const FString& Value)
{
    UBlackboardData* BB = LoadObject<UBlackboardData>(nullptr, *BlackboardPath);
    if (!BB)
    {
        return UCLI_FAIL("Could not load BlackboardData %s", *BlackboardPath)
            .Hint("Use FindAssets with ClassFilter=BlackboardData to find valid paths");
    }

    // Find the key by name
    FBlackboardEntry* FoundEntry = nullptr;
    for (FBlackboardEntry& Entry : BB->Keys)
    {
        if (Entry.EntryName == FName(*KeyName))
        {
            FoundEntry = &Entry;
            break;
        }
    }

    if (!FoundEntry)
    {
        return UCLI_FAIL("Blackboard key %s not found in %s", *KeyName, *BlackboardPath)
            .Hint("Use AddBlackboardKey to create the key first. Valid key names are case-sensitive.");
    }

    if (!FoundEntry->KeyType)
    {
        return UCLI_FAIL("Blackboard key %s has no type assigned", *KeyName)
            .Hint("The key may be corrupt. Remove and re-add it with AddBlackboardKey.");
    }

    // Set default value by writing to the key type's properties directly via UProperty reflection.
    // Each UBlackboardKeyType subclass has its own default value property (e.g. DefaultValue on Int/Float/Bool/String/Name).
    FString TypeName = FoundEntry->KeyType->GetClass()->GetName();
    UObject* KeyTypeObj = FoundEntry->KeyType;

    // Try to find and set a "DefaultValue" property on the key type subclass
    FProperty* DefaultProp = KeyTypeObj->GetClass()->FindPropertyByName(TEXT("DefaultValue"));
    if (DefaultProp)
    {
        void* PropAddr = DefaultProp->ContainerPtrToValuePtr<void>(KeyTypeObj);

        if (FBoolProperty* BoolProp = CastField<FBoolProperty>(DefaultProp))
        {
            BoolProp->SetPropertyValue(PropAddr, Value.ToBool());
        }
        else if (FIntProperty* IntProp = CastField<FIntProperty>(DefaultProp))
        {
            IntProp->SetPropertyValue(PropAddr, FCString::Atoi(*Value));
        }
        else if (FFloatProperty* FloatProp = CastField<FFloatProperty>(DefaultProp))
        {
            FloatProp->SetPropertyValue(PropAddr, FCString::Atof(*Value));
        }
        else if (FDoubleProperty* DoubleProp = CastField<FDoubleProperty>(DefaultProp))
        {
            DoubleProp->SetPropertyValue(PropAddr, FCString::Atod(*Value));
        }
        else if (FStrProperty* StrProp = CastField<FStrProperty>(DefaultProp))
        {
            StrProp->SetPropertyValue(PropAddr, Value);
        }
        else if (FNameProperty* NameProp = CastField<FNameProperty>(DefaultProp))
        {
            NameProp->SetPropertyValue(PropAddr, FName(*Value));
        }
        else if (FStructProperty* StructProp = CastField<FStructProperty>(DefaultProp))
        {
            if (StructProp->Struct == TBaseStructure<FVector>::Get())
            {
                FVector VecVal;
                if (!VecVal.InitFromString(Value))
                {
                    return UCLI_FAIL("Could not parse Vector from '%s'", *Value)
                        .Hint("Use format 'X=1.0 Y=2.0 Z=3.0' for Vector values");
                }
                StructProp->CopyCompleteValue(PropAddr, &VecVal);
            }
            else if (StructProp->Struct == TBaseStructure<FRotator>::Get())
            {
                FRotator RotVal;
                if (!RotVal.InitFromString(Value))
                {
                    return UCLI_FAIL("Could not parse Rotator from '%s'", *Value)
                        .Hint("Use format 'P=0.0 Y=90.0 R=0.0' for Rotator values");
                }
                StructProp->CopyCompleteValue(PropAddr, &RotVal);
            }
            else
            {
                return UCLI_FAIL("Unsupported struct type for DefaultValue on key type %s", *TypeName)
                    .Hint("Supported default value types: Bool, Int, Float, String, Name, Vector, Rotator");
            }
        }
        else
        {
            return UCLI_FAIL("Unsupported property type for DefaultValue on key type %s", *TypeName)
                .Hint("Supported default value types: Bool, Int, Float, String, Name, Vector, Rotator");
        }

        BB->MarkPackageDirty();
        return UCLI_OK(FString::Printf(TEXT("Set %s = %s"), *KeyName, *Value));
    }

    // No DefaultValue property found on this key type
    return UCLI_FAIL("Key type %s does not have a DefaultValue property", *TypeName)
        .Hint("Default values are supported for Bool, Int, Float, String, Name, Vector, Rotator key types. Object/Enum/Class types must be configured in the editor.");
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
