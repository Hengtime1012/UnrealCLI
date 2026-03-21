#include "Blueprint/UCLIBlueprintLibrary.h"

#include "Engine/Blueprint.h"
#include "Engine/BlueprintGeneratedClass.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "K2Node_CallFunction.h"
#include "K2Node_Event.h"
#include "K2Node_CustomEvent.h"
#include "K2Node_Timeline.h"
#include "K2Node_VariableGet.h"
#include "K2Node_VariableSet.h"
#include "K2Node_FunctionEntry.h"
#include "K2Node_MacroInstance.h"
#include "EdGraphSchema_K2.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "Factories/BlueprintFactory.h"
#include "UObject/SavePackage.h"
#include "InputAction.h"
#include "InputMappingContext.h"
#include "EnhancedActionKeyMapping.h"
#include "K2Node_EnhancedInputAction.h"
#include "GameFramework/Actor.h"
#include "GameFramework/Pawn.h"
#include "GameFramework/Character.h"
#include "Components/ActorComponent.h"
#include "Engine/SCS_Node.h"
#include "Engine/SimpleConstructionScript.h"
#include "GameFramework/PlayerController.h"
#include "GameFramework/GameModeBase.h"
#include "Kismet/GameplayStatics.h"
#include "Kismet/KismetSystemLibrary.h"
#include "Kismet/KismetMathLibrary.h"
#include "Kismet/KismetStringLibrary.h"
#include "Engine/TimelineTemplate.h"
#include "Kismet2/CompilerResultsLog.h"
#include "Engine/BlueprintCore.h"
#include "Engine/UserDefinedEnum.h"
#include "Engine/UserDefinedStruct.h"
#include "Kismet2/StructureEditorUtils.h"
#include "UserDefinedStructure/UserDefinedStructEditorData.h"
#include "UCLIResponse.h"

UBlueprint* UUCLIBlueprintLibrary::LoadBlueprintAsset(const FString& BlueprintPath)
{
    UBlueprint* Blueprint = LoadObject<UBlueprint>(nullptr, *BlueprintPath);
    if (!Blueprint)
    {
        // Try appending _C or removing it
        FString AltPath = BlueprintPath;
        if (AltPath.EndsWith(TEXT("_C")))
        {
            AltPath = AltPath.LeftChop(2);
            Blueprint = LoadObject<UBlueprint>(nullptr, *AltPath);
        }
        else
        {
            Blueprint = LoadObject<UBlueprint>(nullptr, *(BlueprintPath + TEXT("_C")));
        }
    }
    return Blueprint;
}

UEdGraph* UUCLIBlueprintLibrary::GetEventGraph(UBlueprint* Blueprint)
{
    if (!Blueprint) return nullptr;

    UEdGraph* EventGraph = FBlueprintEditorUtils::FindEventGraph(Blueprint);
    if (!EventGraph && Blueprint->UbergraphPages.Num() > 0)
    {
        EventGraph = Blueprint->UbergraphPages[0];
    }
    return EventGraph;
}

UEdGraphNode* UUCLIBlueprintLibrary::FindNodeByGuid(UEdGraph* Graph, const FString& GuidString)
{
    if (!Graph) return nullptr;

    FGuid TargetGuid;
    FGuid::Parse(GuidString, TargetGuid);

    for (UEdGraphNode* Node : Graph->Nodes)
    {
        if (Node && Node->NodeGuid == TargetGuid)
        {
            return Node;
        }
    }
    return nullptr;
}

FEdGraphPinType UUCLIBlueprintLibrary::ResolvePinType(const FString& VarType)
{
    FEdGraphPinType PinType;
    PinType.ContainerType = EPinContainerType::None;

    if (VarType.Equals(TEXT("bool"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Boolean;
    }
    else if (VarType.Equals(TEXT("int"), ESearchCase::IgnoreCase) || VarType.Equals(TEXT("int32"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Int;
    }
    else if (VarType.Equals(TEXT("float"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Real;
        PinType.PinSubCategory = UEdGraphSchema_K2::PC_Float;
    }
    else if (VarType.Equals(TEXT("double"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Real;
        PinType.PinSubCategory = UEdGraphSchema_K2::PC_Double;
    }
    else if (VarType.Equals(TEXT("FString"), ESearchCase::IgnoreCase) || VarType.Equals(TEXT("String"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_String;
    }
    else if (VarType.Equals(TEXT("FName"), ESearchCase::IgnoreCase) || VarType.Equals(TEXT("Name"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Name;
    }
    else if (VarType.Equals(TEXT("FText"), ESearchCase::IgnoreCase) || VarType.Equals(TEXT("Text"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Text;
    }
    else if (VarType.Equals(TEXT("FVector"), ESearchCase::IgnoreCase) || VarType.Equals(TEXT("Vector"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Struct;
        PinType.PinSubCategoryObject = TBaseStructure<FVector>::Get();
    }
    else if (VarType.Equals(TEXT("FRotator"), ESearchCase::IgnoreCase) || VarType.Equals(TEXT("Rotator"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Struct;
        PinType.PinSubCategoryObject = TBaseStructure<FRotator>::Get();
    }
    else if (VarType.Equals(TEXT("FTransform"), ESearchCase::IgnoreCase) || VarType.Equals(TEXT("Transform"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Struct;
        PinType.PinSubCategoryObject = TBaseStructure<FTransform>::Get();
    }
    else if (VarType.Equals(TEXT("byte"), ESearchCase::IgnoreCase))
    {
        PinType.PinCategory = UEdGraphSchema_K2::PC_Byte;
    }
    else
    {
        // Try as an object type
        UClass* FoundClass = FindObject<UClass>(nullptr, *VarType);
        if (FoundClass)
        {
            PinType.PinCategory = UEdGraphSchema_K2::PC_Object;
            PinType.PinSubCategoryObject = FoundClass;
        }
        else
        {
            UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Unknown variable type %s"), *VarType);
        }
    }

    return PinType;
}

FString UUCLIBlueprintLibrary::CreateBlueprint(const FString& PackagePath, const FString& Name, const FString& ParentClass)
{
    // Resolve parent class
    UClass* Parent = AActor::StaticClass(); // Default

    if (ParentClass.Equals(TEXT("Actor"), ESearchCase::IgnoreCase))
    {
        Parent = AActor::StaticClass();
    }
    else if (ParentClass.Equals(TEXT("Pawn"), ESearchCase::IgnoreCase))
    {
        Parent = APawn::StaticClass();
    }
    else if (ParentClass.Equals(TEXT("Character"), ESearchCase::IgnoreCase))
    {
        Parent = ACharacter::StaticClass();
    }
    else if (ParentClass.Equals(TEXT("ActorComponent"), ESearchCase::IgnoreCase))
    {
        Parent = UActorComponent::StaticClass();
    }
    else if (ParentClass.Equals(TEXT("PlayerController"), ESearchCase::IgnoreCase))
    {
        Parent = APlayerController::StaticClass();
    }
    else if (ParentClass.Equals(TEXT("GameModeBase"), ESearchCase::IgnoreCase))
    {
        Parent = AGameModeBase::StaticClass();
    }
    else
    {
        // Try to find class by name
        UClass* FoundClass = FindObject<UClass>(nullptr, *ParentClass);
        if (FoundClass)
        {
            Parent = FoundClass;
        }
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Check that the PackagePath is valid, e.g. /Game/Blueprints");
    }

    UBlueprintFactory* Factory = NewObject<UBlueprintFactory>();
    Factory->ParentClass = Parent;

    UBlueprint* NewBlueprint = Cast<UBlueprint>(Factory->FactoryCreateNew(
        UBlueprint::StaticClass(),
        Package,
        FName(*Name),
        RF_Public | RF_Standalone,
        nullptr,
        GWarn
    ));

    if (!NewBlueprint)
    {
        return UCLI_FAIL("Failed to create blueprint %s", *Name)
            .Hint("Valid parent classes include: Actor, Pawn, Character, PlayerController, GameModeBase, ActorComponent");
    }

    FAssetRegistryModule::AssetCreated(NewBlueprint);
    NewBlueprint->MarkPackageDirty();

    // Save the package
    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, NewBlueprint, *PackageFileName, SaveArgs);

    return UCLI_OK(NewBlueprint->GetPathName());
}

FString UUCLIBlueprintLibrary::AddCallFunctionNode(const FString& BlueprintPath, const FString& FunctionName, int32 PosX, int32 PosY)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* EventGraph = GetEventGraph(Blueprint);
    if (!EventGraph)
    {
        return UCLI_FAIL("Could not find EventGraph in %s", *BlueprintPath)
            .Hint("Ensure the blueprint is an Actor-based blueprint with an event graph");
    }

    // Find the function - search in common libraries
    UFunction* Function = nullptr;

    // Search in common classes for the function
    TArray<UClass*> SearchClasses;
    SearchClasses.Add(Blueprint->GeneratedClass);
    SearchClasses.Add(AActor::StaticClass());
    SearchClasses.Add(UGameplayStatics::StaticClass());
    SearchClasses.Add(UKismetSystemLibrary::StaticClass());
    SearchClasses.Add(UKismetMathLibrary::StaticClass());
    SearchClasses.Add(UKismetStringLibrary::StaticClass());

    UClass* FunctionOwnerClass = nullptr;
    for (UClass* SearchClass : SearchClasses)
    {
        if (SearchClass)
        {
            Function = SearchClass->FindFunctionByName(FName(*FunctionName));
            if (Function)
            {
                FunctionOwnerClass = SearchClass;
                break;
            }
        }
    }

    if (!Function)
    {
        // Try to find in any loaded class
        for (TObjectIterator<UClass> It; It; ++It)
        {
            Function = It->FindFunctionByName(FName(*FunctionName));
            if (Function)
            {
                FunctionOwnerClass = *It;
                break;
            }
        }
    }

    if (!Function)
    {
        return UCLI_FAIL("Could not find function %s", *FunctionName)
            .Hint("Use ListFunctionsOnObject to discover available functions on the blueprint's parent class");
    }

    UK2Node_CallFunction* CallNode = NewObject<UK2Node_CallFunction>(EventGraph);
    CallNode->SetFromFunction(Function);
    CallNode->FunctionReference.SetExternalMember(FName(*FunctionName), FunctionOwnerClass);
    CallNode->NodePosX = PosX;
    CallNode->NodePosY = PosY;
    CallNode->CreateNewGuid();
    CallNode->PostPlacedNewNode();
    CallNode->AllocateDefaultPins();

    EventGraph->AddNode(CallNode, false, false);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_OK(CallNode->NodeGuid.ToString());
}

FString UUCLIBlueprintLibrary::AddEventNode(const FString& BlueprintPath, const FString& EventName, int32 PosX, int32 PosY)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* EventGraph = GetEventGraph(Blueprint);
    if (!EventGraph)
    {
        return UCLI_FAIL("Could not find EventGraph in %s", *BlueprintPath)
            .Hint("Ensure the blueprint is an Actor-based blueprint with an event graph");
    }

    // Map event name to function name
    FName EventFuncName;
    if (EventName.Equals(TEXT("BeginPlay"), ESearchCase::IgnoreCase))
    {
        EventFuncName = FName(TEXT("ReceiveBeginPlay"));
    }
    else if (EventName.Equals(TEXT("Tick"), ESearchCase::IgnoreCase))
    {
        EventFuncName = FName(TEXT("ReceiveTick"));
    }
    else if (EventName.Equals(TEXT("EndPlay"), ESearchCase::IgnoreCase))
    {
        EventFuncName = FName(TEXT("ReceiveEndPlay"));
    }
    else if (EventName.Equals(TEXT("ActorBeginOverlap"), ESearchCase::IgnoreCase))
    {
        EventFuncName = FName(TEXT("ReceiveActorBeginOverlap"));
    }
    else if (EventName.Equals(TEXT("ActorEndOverlap"), ESearchCase::IgnoreCase))
    {
        EventFuncName = FName(TEXT("ReceiveActorEndOverlap"));
    }
    else if (EventName.Equals(TEXT("AnyDamage"), ESearchCase::IgnoreCase))
    {
        EventFuncName = FName(TEXT("ReceiveAnyDamage"));
    }
    else if (EventName.Equals(TEXT("ActorHit"), ESearchCase::IgnoreCase))
    {
        EventFuncName = FName(TEXT("ReceiveHit"));
    }
    else
    {
        EventFuncName = FName(*EventName);
    }

    UK2Node_Event* EventNode = NewObject<UK2Node_Event>(EventGraph);
    EventNode->EventReference.SetExternalMember(EventFuncName, AActor::StaticClass());
    EventNode->bOverrideFunction = true;
    EventNode->NodePosX = PosX;
    EventNode->NodePosY = PosY;
    EventNode->CreateNewGuid();
    EventNode->PostPlacedNewNode();
    EventNode->AllocateDefaultPins();

    EventGraph->AddNode(EventNode, false, false);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_OK(EventNode->NodeGuid.ToString());
}

FString UUCLIBlueprintLibrary::AddVariableGetNode(const FString& BlueprintPath, const FString& VariableName, int32 PosX, int32 PosY)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* EventGraph = GetEventGraph(Blueprint);
    if (!EventGraph)
    {
        return UCLI_FAIL("Could not find EventGraph in %s", *BlueprintPath)
            .Hint("Ensure the blueprint is an Actor-based blueprint with an event graph");
    }

    UK2Node_VariableGet* GetNode = NewObject<UK2Node_VariableGet>(EventGraph);
    GetNode->VariableReference.SetSelfMember(FName(*VariableName));
    GetNode->NodePosX = PosX;
    GetNode->NodePosY = PosY;
    GetNode->CreateNewGuid();
    GetNode->PostPlacedNewNode();
    GetNode->AllocateDefaultPins();

    EventGraph->AddNode(GetNode, false, false);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_OK(GetNode->NodeGuid.ToString());
}

FString UUCLIBlueprintLibrary::AddVariableSetNode(const FString& BlueprintPath, const FString& VariableName, int32 PosX, int32 PosY)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* EventGraph = GetEventGraph(Blueprint);
    if (!EventGraph)
    {
        return UCLI_FAIL("Could not find EventGraph in %s", *BlueprintPath)
            .Hint("Ensure the blueprint is an Actor-based blueprint with an event graph");
    }

    UK2Node_VariableSet* SetNode = NewObject<UK2Node_VariableSet>(EventGraph);
    SetNode->VariableReference.SetSelfMember(FName(*VariableName));
    SetNode->NodePosX = PosX;
    SetNode->NodePosY = PosY;
    SetNode->CreateNewGuid();
    SetNode->PostPlacedNewNode();
    SetNode->AllocateDefaultPins();

    EventGraph->AddNode(SetNode, false, false);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_OK(SetNode->NodeGuid.ToString());
}

bool UUCLIBlueprintLibrary::ConnectPins(const FString& BlueprintPath, const FString& SourceNodeGuid, const FString& SourcePinName, const FString& TargetNodeGuid, const FString& TargetPinName)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* EventGraph = GetEventGraph(Blueprint);
    if (!EventGraph)
    {
        return UCLI_BOOL_FAIL("Could not find EventGraph in %s", *BlueprintPath)
            .Hint("Ensure the blueprint is an Actor-based blueprint with an event graph");
    }

    UEdGraphNode* SourceNode = FindNodeByGuid(EventGraph, SourceNodeGuid);
    UEdGraphNode* TargetNode = FindNodeByGuid(EventGraph, TargetNodeGuid);

    if (!SourceNode || !TargetNode)
    {
        return UCLI_BOOL_FAIL("Could not find source node (%s) or target node (%s)", *SourceNodeGuid, *TargetNodeGuid)
            .Hint("Node GUIDs are returned by AddCallFunctionNode, AddEventNode, AddCustomEvent, etc. Verify the GUIDs are correct");
    }

    UEdGraphPin* SourcePin = nullptr;
    UEdGraphPin* TargetPin = nullptr;

    for (UEdGraphPin* Pin : SourceNode->Pins)
    {
        if (Pin->PinName.ToString() == SourcePinName)
        {
            SourcePin = Pin;
            break;
        }
    }

    for (UEdGraphPin* Pin : TargetNode->Pins)
    {
        if (Pin->PinName.ToString() == TargetPinName)
        {
            TargetPin = Pin;
            break;
        }
    }

    if (!SourcePin || !TargetPin)
    {
        return UCLI_BOOL_FAIL("Could not find pins: Source=%s Target=%s", *SourcePinName, *TargetPinName)
            .Hint("Common pin names: 'then' (exec output), 'execute' (exec input), 'ReturnValue', 'self'. Pin names are case-sensitive");
    }

    const UEdGraphSchema* Schema = EventGraph->GetSchema();
    if (!Schema)
    {
        return UCLI_BOOL_FAIL("Could not get graph schema for %s", *BlueprintPath)
            .Hint("This is an internal error - try recompiling the blueprint first with CompileBlueprint");
    }

    bool bResult = Schema->TryCreateConnection(SourcePin, TargetPin);

    if (bResult)
    {
        Blueprint->MarkPackageDirty();
        FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
    }

    return bResult;
}

bool UUCLIBlueprintLibrary::AddVariable(const FString& BlueprintPath, const FString& VarName, const FString& VarType)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FEdGraphPinType PinType = ResolvePinType(VarType);
    if (PinType.PinCategory == NAME_None)
    {
        return UCLI_BOOL_FAIL("Unknown variable type '%s'", *VarType)
            .Hint("Valid pin/variable types: bool, int, float, string, Vector, Rotator, Transform, Object, Class, Enum, Name, Text, byte, double");
    }

    FName VarFName(*VarName);
    bool bResult = FBlueprintEditorUtils::AddMemberVariable(Blueprint, VarFName, PinType);

    if (bResult)
    {
        Blueprint->MarkPackageDirty();
        FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
    }

    return bResult;
}

FString UUCLIBlueprintLibrary::CompileBlueprint(const FString& BlueprintPath)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint: %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FKismetEditorUtilities::CompileBlueprint(Blueprint, EBlueprintCompileOptions::None);

    if (Blueprint->Status == BS_Error)
    {
        FString ErrorMsg;
        // Collect errors from the message log
        for (UEdGraph* Graph : Blueprint->UbergraphPages)
        {
            if (!Graph) continue;
            for (UEdGraphNode* Node : Graph->Nodes)
            {
                if (Node && Node->bHasCompilerMessage && Node->ErrorType <= EMessageSeverity::Error)
                {
                    ErrorMsg += Node->ErrorMsg + TEXT("\n");
                }
            }
        }
        if (ErrorMsg.IsEmpty())
        {
            ErrorMsg = TEXT("Blueprint compilation failed with errors");
        }
        return UCLI_FAIL("Compilation failed: %s", *ErrorMsg)
            .Hint("Check node connections and variable types. Use ListVariables and ListFunctions to inspect the blueprint");
    }

    return UCLI_OK(TEXT("Compilation succeeded"));
}

bool UUCLIBlueprintLibrary::DeleteNode(const FString& BlueprintPath, const FString& NodeGuid)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* EventGraph = GetEventGraph(Blueprint);
    if (!EventGraph)
    {
        return UCLI_BOOL_FAIL("Could not find EventGraph in %s", *BlueprintPath)
            .Hint("Ensure the blueprint is an Actor-based blueprint with an event graph");
    }

    UEdGraphNode* Node = FindNodeByGuid(EventGraph, NodeGuid);
    if (!Node)
    {
        return UCLI_BOOL_FAIL("Could not find node with GUID %s", *NodeGuid)
            .Hint("Node GUIDs are returned by AddCallFunctionNode, AddEventNode, AddCustomEvent, etc. Verify the GUID is correct");
    }

    FBlueprintEditorUtils::RemoveNode(Blueprint, Node, true);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_BOOL_OK();
}

// ---- NEW FUNCTIONS ----

FString UUCLIBlueprintLibrary::AddCustomEvent(const FString& BlueprintPath, const FString& EventName, int32 PosX, int32 PosY)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* EventGraph = GetEventGraph(Blueprint);
    if (!EventGraph)
    {
        return UCLI_FAIL("Could not find EventGraph in %s", *BlueprintPath)
            .Hint("Ensure the blueprint is an Actor-based blueprint with an event graph");
    }

    UK2Node_CustomEvent* CustomEventNode = NewObject<UK2Node_CustomEvent>(EventGraph);
    CustomEventNode->CustomFunctionName = FName(*EventName);
    CustomEventNode->NodePosX = PosX;
    CustomEventNode->NodePosY = PosY;
    CustomEventNode->CreateNewGuid();
    CustomEventNode->PostPlacedNewNode();
    CustomEventNode->AllocateDefaultPins();

    EventGraph->AddNode(CustomEventNode, false, false);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_OK(CustomEventNode->NodeGuid.ToString());
}

FString UUCLIBlueprintLibrary::AddTimeline(const FString& BlueprintPath, const FString& TimelineName, float Length, int32 PosX, int32 PosY)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* EventGraph = GetEventGraph(Blueprint);
    if (!EventGraph)
    {
        return UCLI_FAIL("Could not find EventGraph in %s", *BlueprintPath)
            .Hint("Ensure the blueprint is an Actor-based blueprint with an event graph");
    }

    // Create the timeline template
    FName TimelineFName(*TimelineName);
    UTimelineTemplate* TimelineTemplate = FBlueprintEditorUtils::AddNewTimeline(Blueprint, TimelineFName);
    if (!TimelineTemplate)
    {
        return UCLI_FAIL("Failed to create timeline template %s", *TimelineName)
            .Hint("Ensure the timeline name is unique within the blueprint");
    }

    TimelineTemplate->TimelineLength = Length;

    // Find the timeline node that was created
    for (UEdGraphNode* Node : EventGraph->Nodes)
    {
        UK2Node_Timeline* TimelineNode = Cast<UK2Node_Timeline>(Node);
        if (TimelineNode && TimelineNode->TimelineName == TimelineFName)
        {
            TimelineNode->NodePosX = PosX;
            TimelineNode->NodePosY = PosY;

            Blueprint->MarkPackageDirty();
            FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

            return UCLI_OK(TimelineNode->NodeGuid.ToString());
        }
    }

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_FAIL("Timeline template created but timeline node not found in EventGraph for %s", *TimelineName)
        .Hint("This is an internal error - the timeline was created but the node could not be located");
}

FString UUCLIBlueprintLibrary::CreateBlueprintInterface(const FString& PackagePath, const FString& Name)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Check that the PackagePath is valid, e.g. /Game/Interfaces");
    }

    UBlueprint* Interface = FKismetEditorUtilities::CreateBlueprint(
        UInterface::StaticClass(),
        Package,
        FName(*Name),
        BPTYPE_Interface,
        UBlueprint::StaticClass(),
        UBlueprintGeneratedClass::StaticClass()
    );

    if (!Interface)
    {
        return UCLI_FAIL("Failed to create blueprint interface %s", *Name)
            .Hint("Ensure the name is valid and does not conflict with existing assets");
    }

    FAssetRegistryModule::AssetCreated(Interface);
    Interface->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, Interface, *PackageFileName, SaveArgs);

    return UCLI_OK(Interface->GetPathName());
}

bool UUCLIBlueprintLibrary::AddInterfaceToBlueprint(const FString& BlueprintPath, const FString& InterfacePath)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UBlueprint* InterfaceBP = LoadObject<UBlueprint>(nullptr, *InterfacePath);
    if (!InterfaceBP || !InterfaceBP->GeneratedClass)
    {
        return UCLI_BOOL_FAIL("Could not load interface %s", *InterfacePath)
            .Hint("Use FindAssets with ClassFilter=BlueprintInterface to find valid interface paths, or create one with CreateBlueprintInterface");
    }

    // Check if already implemented
    for (const FBPInterfaceDescription& Desc : Blueprint->ImplementedInterfaces)
    {
        if (Desc.Interface == InterfaceBP->GeneratedClass)
        {
            UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: Interface %s already implemented"), *InterfacePath);
            return true;
        }
    }

    FBlueprintEditorUtils::ImplementNewInterface(Blueprint, InterfaceBP->GeneratedClass->GetClassPathName());

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_BOOL_OK();
}

FString UUCLIBlueprintLibrary::AddMacroNode(const FString& BlueprintPath, const FString& MacroName)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* MacroGraph = FBlueprintEditorUtils::CreateNewGraph(
        Blueprint,
        FName(*MacroName),
        UEdGraph::StaticClass(),
        UEdGraphSchema_K2::StaticClass()
    );

    if (!MacroGraph)
    {
        return UCLI_FAIL("Failed to create macro %s", *MacroName)
            .Hint("Ensure the macro name is unique within the blueprint");
    }

    Blueprint->MacroGraphs.Add(MacroGraph);
    FBlueprintEditorUtils::AddMacroGraph(Blueprint, MacroGraph, false, nullptr);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_OK(MacroGraph->GetName());
}

FString UUCLIBlueprintLibrary::AddFunctionGraph(const FString& BlueprintPath, const FString& FunctionName)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UEdGraph* FuncGraph = FBlueprintEditorUtils::CreateNewGraph(
        Blueprint,
        FName(*FunctionName),
        UEdGraph::StaticClass(),
        UEdGraphSchema_K2::StaticClass()
    );

    if (!FuncGraph)
    {
        return UCLI_FAIL("Failed to create function graph %s", *FunctionName)
            .Hint("Ensure the function name is unique within the blueprint. Use ListFunctions to see existing functions");
    }

    FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint, FuncGraph, false, nullptr);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_OK(FuncGraph->GetName());
}

bool UUCLIBlueprintLibrary::AddDelegate(const FString& BlueprintPath, const FString& DelegateName)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FEdGraphPinType PinType;
    PinType.PinCategory = UEdGraphSchema_K2::PC_MCDelegate;

    FName DelegateFName(*DelegateName);
    bool bResult = FBlueprintEditorUtils::AddMemberVariable(Blueprint, DelegateFName, PinType);

    if (bResult)
    {
        Blueprint->MarkPackageDirty();
        FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
    }

    return bResult;
}

bool UUCLIBlueprintLibrary::SetVariableDefaultValue(const FString& BlueprintPath, const FString& VariableName, const FString& DefaultValue)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FName VarFName(*VariableName);
    FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, VarFName, nullptr, TEXT("DefaultValue"), DefaultValue);

    // Also try to set the CDO value
    if (Blueprint->GeneratedClass)
    {
        UObject* CDO = Blueprint->GeneratedClass->GetDefaultObject();
        if (CDO)
        {
            FProperty* Property = Blueprint->GeneratedClass->FindPropertyByName(VarFName);
            if (Property)
            {
                Property->ImportText_Direct(*DefaultValue, Property->ContainerPtrToValuePtr<void>(CDO), CDO, PPF_None);
            }
        }
    }

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_BOOL_OK();
}

bool UUCLIBlueprintLibrary::SetVariableCategory(const FString& BlueprintPath, const FString& VariableName, const FString& Category)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FName VarFName(*VariableName);
    FBlueprintEditorUtils::SetBlueprintVariableCategory(Blueprint, VarFName, nullptr, FText::FromString(Category));

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_BOOL_OK();
}

bool UUCLIBlueprintLibrary::SetVariableExposure(const FString& BlueprintPath, const FString& VariableName, bool bExposeOnSpawn, bool bReadOnly)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FName VarFName(*VariableName);

    if (bExposeOnSpawn)
    {
        FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, VarFName, nullptr, FBlueprintMetadata::MD_ExposeOnSpawn, TEXT("true"));
    }
    else
    {
        FBlueprintEditorUtils::RemoveBlueprintVariableMetaData(Blueprint, VarFName, nullptr, FBlueprintMetadata::MD_ExposeOnSpawn);
    }

    if (bReadOnly)
    {
        FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, VarFName, nullptr, FBlueprintMetadata::MD_Private, TEXT("true"));
    }
    else
    {
        FBlueprintEditorUtils::RemoveBlueprintVariableMetaData(Blueprint, VarFName, nullptr, FBlueprintMetadata::MD_Private);
    }

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_BOOL_OK();
}

bool UUCLIBlueprintLibrary::AddLocalVariable(const FString& BlueprintPath, const FString& FunctionName, const FString& VarName, const FString& VarType)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    // Find the function graph
    UEdGraph* FuncGraph = nullptr;
    for (UEdGraph* Graph : Blueprint->FunctionGraphs)
    {
        if (Graph && Graph->GetFName() == FName(*FunctionName))
        {
            FuncGraph = Graph;
            break;
        }
    }

    if (!FuncGraph)
    {
        return UCLI_BOOL_FAIL("Could not find function %s in blueprint %s", *FunctionName, *BlueprintPath)
            .Hint("Use ListFunctions to see existing functions on the blueprint, or create one with AddFunctionGraph");
    }

    FEdGraphPinType PinType = ResolvePinType(VarType);
    if (PinType.PinCategory == NAME_None)
    {
        return UCLI_BOOL_FAIL("Unknown variable type '%s'", *VarType)
            .Hint("Valid pin/variable types: bool, int, float, string, Vector, Rotator, Transform, Object, Class, Enum, Name, Text, byte, double");
    }

    FBPVariableDescription NewVar;
    NewVar.VarName = FName(*VarName);
    NewVar.VarGuid = FGuid::NewGuid();
    NewVar.VarType = PinType;
    NewVar.FriendlyName = VarName;

    FBlueprintEditorUtils::AddLocalVariable(Blueprint, FuncGraph, NewVar.VarName, NewVar.VarType);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_BOOL_OK();
}

bool UUCLIBlueprintLibrary::SetNodeComment(const FString& BlueprintPath, const FString& NodeGuid, const FString& Comment)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    // Search all graphs for the node
    TArray<UEdGraph*> AllGraphs;
    Blueprint->GetAllGraphs(AllGraphs);

    for (UEdGraph* Graph : AllGraphs)
    {
        UEdGraphNode* Node = FindNodeByGuid(Graph, NodeGuid);
        if (Node)
        {
            Node->NodeComment = Comment;
            Node->bCommentBubbleVisible = true;
            Node->bCommentBubblePinned = true;

            Blueprint->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Could not find node with GUID %s", *NodeGuid)
        .Hint("Node GUIDs are returned by AddCallFunctionNode, AddEventNode, AddCustomEvent, etc. Verify the GUID is correct");
}

FString UUCLIBlueprintLibrary::AddCollapseNode(const FString& BlueprintPath, const FString& FunctionName)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    // Create a new function graph (collapse target)
    UEdGraph* FuncGraph = FBlueprintEditorUtils::CreateNewGraph(
        Blueprint,
        FName(*FunctionName),
        UEdGraph::StaticClass(),
        UEdGraphSchema_K2::StaticClass()
    );

    if (!FuncGraph)
    {
        return UCLI_FAIL("Failed to create collapsed function %s", *FunctionName)
            .Hint("Ensure the function name is unique within the blueprint. Use ListFunctions to see existing functions");
    }

    FBlueprintEditorUtils::AddFunctionGraph<UClass>(Blueprint, FuncGraph, false, nullptr);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_OK(FuncGraph->GetName());
}

FString UUCLIBlueprintLibrary::ListFunctions(const FString& BlueprintPath)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    TArray<FString> FunctionNames;
    for (UEdGraph* Graph : Blueprint->FunctionGraphs)
    {
        if (Graph)
        {
            FunctionNames.Add(Graph->GetName());
        }
    }

    return UCLI_OK(FString::Join(FunctionNames, TEXT(",")));
}

FString UUCLIBlueprintLibrary::ListVariables(const FString& BlueprintPath)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    TArray<FString> VarNames;
    for (const FBPVariableDescription& Var : Blueprint->NewVariables)
    {
        VarNames.Add(Var.VarName.ToString());
    }

    return UCLI_OK(FString::Join(VarNames, TEXT(",")));
}

bool UUCLIBlueprintLibrary::AddBreakpoint(const FString& BlueprintPath, const FString& NodeGuid)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    // UE 5.7: UBreakpoint and Blueprint->Breakpoints were removed. Breakpoints are now managed by the Kismet debugger.
    UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: AddBreakpoint is not supported in UE 5.7+. Breakpoints are now managed by the Kismet debugger. (node: %s)"), *NodeGuid);
    return UCLI_BOOL_FAIL("AddBreakpoint is not supported in UE 5.7+")
        .Hint("Breakpoints are now managed by the Kismet debugger in UE 5.7. Use the editor UI to set breakpoints");
}

bool UUCLIBlueprintLibrary::RemoveBreakpoint(const FString& BlueprintPath, const FString& NodeGuid)
{
    // UE 5.7: UBreakpoint and Blueprint->Breakpoints were removed. Breakpoints are now managed by the Kismet debugger.
    UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: RemoveBreakpoint is not supported in UE 5.7+. Breakpoints are now managed by the Kismet debugger. (blueprint: %s, node: %s)"), *BlueprintPath, *NodeGuid);
    return UCLI_BOOL_FAIL("RemoveBreakpoint is not supported in UE 5.7+")
        .Hint("Breakpoints are now managed by the Kismet debugger in UE 5.7. Use the editor UI to manage breakpoints");
}

bool UUCLIBlueprintLibrary::ReparentBlueprint(const FString& BlueprintPath, const FString& NewParentClass)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UClass* NewParent = nullptr;

    if (NewParentClass.Equals(TEXT("Actor"), ESearchCase::IgnoreCase))
    {
        NewParent = AActor::StaticClass();
    }
    else if (NewParentClass.Equals(TEXT("Pawn"), ESearchCase::IgnoreCase))
    {
        NewParent = APawn::StaticClass();
    }
    else if (NewParentClass.Equals(TEXT("Character"), ESearchCase::IgnoreCase))
    {
        NewParent = ACharacter::StaticClass();
    }
    else if (NewParentClass.Equals(TEXT("ActorComponent"), ESearchCase::IgnoreCase))
    {
        NewParent = UActorComponent::StaticClass();
    }
    else if (NewParentClass.Equals(TEXT("PlayerController"), ESearchCase::IgnoreCase))
    {
        NewParent = APlayerController::StaticClass();
    }
    else if (NewParentClass.Equals(TEXT("GameModeBase"), ESearchCase::IgnoreCase))
    {
        NewParent = AGameModeBase::StaticClass();
    }
    else
    {
        NewParent = FindObject<UClass>(nullptr, *NewParentClass);
    }

    if (!NewParent)
    {
        return UCLI_BOOL_FAIL("Could not find parent class %s", *NewParentClass)
            .Hint("Valid parent classes include: Actor, Pawn, Character, PlayerController, GameModeBase, ActorComponent");
    }

    Blueprint->ParentClass = NewParent;
    FBlueprintEditorUtils::RefreshAllNodes(Blueprint);
    FKismetEditorUtilities::CompileBlueprint(Blueprint);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_BOOL_OK();
}

// ---- P2: Variable Replication & Metadata ----

bool UUCLIBlueprintLibrary::SetVariableReplicated(const FString& BlueprintPath, const FString& VariableName, bool bReplicated)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FName VarFName(*VariableName);

    // Find the variable description
    for (FBPVariableDescription& Var : Blueprint->NewVariables)
    {
        if (Var.VarName == VarFName)
        {
            if (bReplicated)
            {
                Var.PropertyFlags |= CPF_Net;
            }
            else
            {
                Var.PropertyFlags &= ~CPF_Net;
                Var.PropertyFlags &= ~CPF_RepNotify;
                Var.RepNotifyFunc = NAME_None;
            }

            FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, VarFName, nullptr, TEXT("Replicated"), bReplicated ? TEXT("true") : TEXT("false"));

            Blueprint->MarkPackageDirty();
            FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Could not find variable %s in blueprint %s", *VariableName, *BlueprintPath)
        .Hint("Use ListVariables to see existing variables on the blueprint");
}

bool UUCLIBlueprintLibrary::SetVariableRepNotify(const FString& BlueprintPath, const FString& VariableName, const FString& OnRepFunctionName)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FName VarFName(*VariableName);

    for (FBPVariableDescription& Var : Blueprint->NewVariables)
    {
        if (Var.VarName == VarFName)
        {
            Var.PropertyFlags |= CPF_Net | CPF_RepNotify;
            Var.RepNotifyFunc = FName(*OnRepFunctionName);

            Blueprint->MarkPackageDirty();
            FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Could not find variable %s in blueprint %s", *VariableName, *BlueprintPath)
        .Hint("Use ListVariables to see existing variables on the blueprint");
}

bool UUCLIBlueprintLibrary::SetVariableTooltip(const FString& BlueprintPath, const FString& VariableName, const FString& Tooltip)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FName VarFName(*VariableName);
    FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, VarFName, nullptr, TEXT("tooltip"), Tooltip);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_BOOL_OK();
}

FString UUCLIBlueprintLibrary::CreateUserDefinedEnum(const FString& PackagePath, const FString& Name)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Check that the PackagePath is valid, e.g. /Game/Enums");
    }

    UUserDefinedEnum* NewEnum = NewObject<UUserDefinedEnum>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!NewEnum)
    {
        return UCLI_FAIL("Failed to create user defined enum %s", *Name)
            .Hint("Ensure the name is valid and does not conflict with existing assets");
    }

    TArray<TPair<FName, int64>> EmptyEnums;
    NewEnum->SetEnums(EmptyEnums, UEnum::ECppForm::Namespaced);

    FAssetRegistryModule::AssetCreated(NewEnum);
    NewEnum->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, NewEnum, *PackageFileName, SaveArgs);

    return UCLI_OK(NewEnum->GetPathName());
}

bool UUCLIBlueprintLibrary::AddEnumEntry(const FString& EnumPath, const FString& EntryName, int32 Value)
{
    UUserDefinedEnum* Enum = LoadObject<UUserDefinedEnum>(nullptr, *EnumPath);
    if (!Enum)
    {
        return UCLI_BOOL_FAIL("Could not load enum %s", *EnumPath)
            .Hint("Use FindAssets with ClassFilter=UserDefinedEnum to find valid enum paths, or create one with CreateUserDefinedEnum");
    }

    // Get existing enumerators
    TArray<TPair<FName, int64>> Enumerators;
    for (int32 i = 0; i < Enum->NumEnums() - 1; ++i) // -1 to skip _MAX
    {
        Enumerators.Add(TPair<FName, int64>(Enum->GetNameByIndex(i), Enum->GetValueByIndex(i)));
    }

    // Add new entry
    FString QualifiedName = Enum->GetName() + TEXT("::") + EntryName;
    Enumerators.Add(TPair<FName, int64>(FName(*QualifiedName), (int64)Value));

    Enum->SetEnums(Enumerators, UEnum::ECppForm::Namespaced);

    // Set the display name
    Enum->DisplayNameMap.Add(FName(*QualifiedName), FText::FromString(EntryName));

    Enum->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLIBlueprintLibrary::CreateUserDefinedStruct(const FString& PackagePath, const FString& Name)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Check that the PackagePath is valid, e.g. /Game/Structs");
    }

    UUserDefinedStruct* NewStruct = FStructureEditorUtils::CreateUserDefinedStruct(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!NewStruct)
    {
        return UCLI_FAIL("Failed to create user defined struct %s", *Name)
            .Hint("Ensure the name is valid and does not conflict with existing assets");
    }

    FAssetRegistryModule::AssetCreated(NewStruct);
    NewStruct->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, NewStruct, *PackageFileName, SaveArgs);

    return UCLI_OK(NewStruct->GetPathName());
}

bool UUCLIBlueprintLibrary::AddStructMember(const FString& StructPath, const FString& MemberName, const FString& MemberType)
{
    UUserDefinedStruct* Struct = LoadObject<UUserDefinedStruct>(nullptr, *StructPath);
    if (!Struct)
    {
        return UCLI_BOOL_FAIL("Could not load struct %s", *StructPath)
            .Hint("Use FindAssets with ClassFilter=UserDefinedStruct to find valid struct paths, or create one with CreateUserDefinedStruct");
    }

    FEdGraphPinType PinType = ResolvePinType(MemberType);
    if (PinType.PinCategory == NAME_None)
    {
        return UCLI_BOOL_FAIL("Could not resolve type '%s' for struct member", *MemberType)
            .Hint("Valid pin/variable types: bool, int, float, string, Vector, Rotator, Transform, Object, Class, Enum, Name, Text, byte, double");
    }

    bool bResult = FStructureEditorUtils::AddVariable(Struct, PinType);
    if (bResult)
    {
        // Rename the last added variable to the desired name
        TArray<FStructVariableDescription>& VarDescArray = FStructureEditorUtils::GetVarDesc(Struct);
        if (VarDescArray.Num() > 0)
        {
            FStructVariableDescription& LastVar = VarDescArray.Last();
            FStructureEditorUtils::RenameVariable(Struct, LastVar.VarGuid, MemberName);
        }

        Struct->MarkPackageDirty();
    }

    return bResult;
}

bool UUCLIBlueprintLibrary::SetVariableEditCondition(const FString& BlueprintPath, const FString& VariableName, const FString& EditConditionExpression)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FName VarFName(*VariableName);
    FBlueprintEditorUtils::SetBlueprintVariableMetaData(Blueprint, VarFName, nullptr, TEXT("EditCondition"), EditConditionExpression);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_BOOL_OK();
}

FString UUCLIBlueprintLibrary::AddBlueprintComponent(const FString& BlueprintPath, const FString& ComponentClass, const FString& ComponentName, const FString& AttachToComponent)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    // Ensure SCS exists
    if (!Blueprint->SimpleConstructionScript)
    {
        return UCLI_FAIL("Blueprint %s has no SimpleConstructionScript", *BlueprintPath)
            .Hint("Only Actor-based blueprints have a SimpleConstructionScript. Ensure the blueprint's parent is Actor, Pawn, or Character");
    }

    // Find the component class
    UClass* CompClass = FindObject<UClass>(nullptr, *ComponentClass);
    if (!CompClass)
    {
        FString FullClassName = TEXT("/Script/Engine.") + ComponentClass;
        CompClass = FindObject<UClass>(nullptr, *FullClassName);
    }
    if (!CompClass)
    {
        // Try HeadMountedDisplay module for camera-related
        FString HMDClassName = TEXT("/Script/HeadMountedDisplay.") + ComponentClass;
        CompClass = FindObject<UClass>(nullptr, *HMDClassName);
    }
    if (!CompClass || !CompClass->IsChildOf(UActorComponent::StaticClass()))
    {
        return UCLI_FAIL("Could not find component class %s", *ComponentClass)
            .Hint("Common component classes: StaticMeshComponent, SkeletalMeshComponent, CameraComponent, SpringArmComponent, BoxComponent, SphereComponent, CapsuleComponent, AudioComponent, PointLightComponent, SpotLightComponent");
    }

    // Create the SCS node
    USCS_Node* NewNode = Blueprint->SimpleConstructionScript->CreateNode(CompClass, FName(*ComponentName));
    if (!NewNode)
    {
        return UCLI_FAIL("Failed to create SCS node for %s", *ComponentName)
            .Hint("Ensure the component name is unique within the blueprint");
    }

    // Set the variable name
    NewNode->SetVariableName(FName(*ComponentName));

    // Find parent node to attach to
    if (!AttachToComponent.IsEmpty())
    {
        // Search existing SCS nodes for the parent
        TArray<USCS_Node*> AllNodes = Blueprint->SimpleConstructionScript->GetAllNodes();
        USCS_Node* ParentNode = nullptr;
        for (USCS_Node* Node : AllNodes)
        {
            if (Node && Node->GetVariableName().ToString() == AttachToComponent)
            {
                ParentNode = Node;
                break;
            }
        }

        if (ParentNode)
        {
            ParentNode->AddChildNode(NewNode);
        }
        else
        {
            Blueprint->SimpleConstructionScript->AddNode(NewNode);
        }
    }
    else
    {
        Blueprint->SimpleConstructionScript->AddNode(NewNode);
    }

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(Blueprint);

    return UCLI_OK(NewNode->GetVariableName().ToString());
}

bool UUCLIBlueprintLibrary::SetBlueprintComponentProperty(const FString& BlueprintPath, const FString& ComponentName, const FString& PropertyName, const FString& PropertyValue)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint || !Blueprint->SimpleConstructionScript)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint or SCS for %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths. Only Actor-based blueprints have SCS");
    }

    // Find the SCS node by variable name
    TArray<USCS_Node*> AllNodes = Blueprint->SimpleConstructionScript->GetAllNodes();
    USCS_Node* TargetNode = nullptr;
    for (USCS_Node* Node : AllNodes)
    {
        if (Node && Node->GetVariableName().ToString() == ComponentName)
        {
            TargetNode = Node;
            break;
        }
    }

    if (!TargetNode || !TargetNode->ComponentTemplate)
    {
        return UCLI_BOOL_FAIL("Could not find SCS component %s in %s", *ComponentName, *BlueprintPath)
            .Hint("Use AddBlueprintComponent to add a component first. Component names are case-sensitive");
    }

    UActorComponent* Template = TargetNode->ComponentTemplate;

    // Find the property
    FProperty* Prop = Template->GetClass()->FindPropertyByName(FName(*PropertyName));
    if (!Prop)
    {
        return UCLI_BOOL_FAIL("Property %s not found on component %s", *PropertyName, *ComponentName)
            .Hint("Use DescribeObject to list available properties on the component class");
    }

    // Set the property value
    void* ValuePtr = Prop->ContainerPtrToValuePtr<void>(Template);

    if (FBoolProperty* BoolProp = CastField<FBoolProperty>(Prop))
    {
        BoolProp->SetPropertyValue(ValuePtr, PropertyValue.Equals(TEXT("true"), ESearchCase::IgnoreCase) || PropertyValue == TEXT("1"));
    }
    else if (FFloatProperty* FloatProp = CastField<FFloatProperty>(Prop))
    {
        FloatProp->SetPropertyValue(ValuePtr, FCString::Atof(*PropertyValue));
    }
    else if (FDoubleProperty* DoubleProp = CastField<FDoubleProperty>(Prop))
    {
        DoubleProp->SetPropertyValue(ValuePtr, FCString::Atod(*PropertyValue));
    }
    else if (FIntProperty* IntProp = CastField<FIntProperty>(Prop))
    {
        IntProp->SetPropertyValue(ValuePtr, FCString::Atoi(*PropertyValue));
    }
    else if (FStrProperty* StrProp = CastField<FStrProperty>(Prop))
    {
        StrProp->SetPropertyValue(ValuePtr, PropertyValue);
    }
    else if (FNameProperty* NameProp = CastField<FNameProperty>(Prop))
    {
        NameProp->SetPropertyValue(ValuePtr, FName(*PropertyValue));
    }
    else if (FObjectPropertyBase* ObjProp = CastField<FObjectPropertyBase>(Prop))
    {
        // Try to load the object from the path
        UObject* Obj = StaticLoadObject(ObjProp->PropertyClass, nullptr, *PropertyValue);
        if (Obj)
        {
            ObjProp->SetObjectPropertyValue(ValuePtr, Obj);
        }
        else
        {
            return UCLI_BOOL_FAIL("Could not load object %s for property %s", *PropertyValue, *PropertyName)
                .Hint("Use FindAssets to find valid asset paths for the property value");
        }
    }
    else if (FClassProperty* ClassProp = CastField<FClassProperty>(Prop))
    {
        UClass* ClassObj = StaticLoadClass(UObject::StaticClass(), nullptr, *PropertyValue);
        if (ClassObj)
        {
            ClassProp->SetObjectPropertyValue(ValuePtr, ClassObj);
        }
        else
        {
            return UCLI_BOOL_FAIL("Could not load class %s for property %s", *PropertyValue, *PropertyName)
                .Hint("Use FindAssets to find valid class paths for the property value");
        }
    }
    else
    {
        // Try generic import from text
        Prop->ImportText_Direct(*PropertyValue, ValuePtr, Template, PPF_None);
    }

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);

    return UCLI_BOOL_OK();
}

bool UUCLIBlueprintLibrary::RemoveVariable(const FString& BlueprintPath, const FString& VariableName)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_BOOL_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    FName VarFName(*VariableName);
    FBlueprintEditorUtils::RemoveMemberVariable(Blueprint, VarFName);
    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);

    return UCLI_BOOL_OK();
}

// ---- ENHANCED INPUT ----

FString UUCLIBlueprintLibrary::CreateInputAction(const FString& PackagePath, const FString& Name, const FString& ValueType)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Check that the PackagePath is valid, e.g. /Game/Input");
    }

    UInputAction* InputAction = NewObject<UInputAction>(Package, *Name, RF_Public | RF_Standalone);
    if (!InputAction)
    {
        return UCLI_FAIL("Failed to create InputAction %s", *Name)
            .Hint("Ensure the name is valid and does not conflict with existing assets");
    }

    // Set value type
    if (ValueType.Equals(TEXT("Digital"), ESearchCase::IgnoreCase) || ValueType.Equals(TEXT("Bool"), ESearchCase::IgnoreCase))
    {
        InputAction->ValueType = EInputActionValueType::Boolean;
    }
    else if (ValueType.Equals(TEXT("Axis1D"), ESearchCase::IgnoreCase) || ValueType.Equals(TEXT("Float"), ESearchCase::IgnoreCase))
    {
        InputAction->ValueType = EInputActionValueType::Axis1D;
    }
    else if (ValueType.Equals(TEXT("Axis2D"), ESearchCase::IgnoreCase) || ValueType.Equals(TEXT("Vector2D"), ESearchCase::IgnoreCase))
    {
        InputAction->ValueType = EInputActionValueType::Axis2D;
    }
    else if (ValueType.Equals(TEXT("Axis3D"), ESearchCase::IgnoreCase) || ValueType.Equals(TEXT("Vector"), ESearchCase::IgnoreCase))
    {
        InputAction->ValueType = EInputActionValueType::Axis3D;
    }

    FAssetRegistryModule::AssetCreated(InputAction);
    InputAction->MarkPackageDirty();

    return UCLI_OK(InputAction->GetPathName());
}

bool UUCLIBlueprintLibrary::AddInputMapping(const FString& MappingContextPath, const FString& InputActionPath, const FString& Key)
{
    UInputMappingContext* IMC = LoadObject<UInputMappingContext>(nullptr, *MappingContextPath);
    if (!IMC)
    {
        return UCLI_BOOL_FAIL("Could not load InputMappingContext %s", *MappingContextPath)
            .Hint("Use FindAssets with ClassFilter=InputMappingContext to find valid mapping context paths");
    }

    UInputAction* IA = LoadObject<UInputAction>(nullptr, *InputActionPath);
    if (!IA)
    {
        return UCLI_BOOL_FAIL("Could not load InputAction %s", *InputActionPath)
            .Hint("Use FindAssets with ClassFilter=InputAction to find valid input action paths, or create one with CreateInputAction");
    }

    FKey InputKey(*Key);
    if (!InputKey.IsValid())
    {
        return UCLI_BOOL_FAIL("Invalid key '%s'", *Key)
            .Hint("Valid keys include: W, A, S, D, SpaceBar, LeftShift, LeftMouseButton, RightMouseButton, Gamepad_LeftThumbstick, Gamepad_RightThumbstick, etc.");
    }

    FEnhancedActionKeyMapping NewMapping(IA, InputKey);

    // Mappings is protected in UE 5.7 — use reflection to add to DefaultKeyMappings.Mappings
    FProperty* DefaultKeyMappingsProp = IMC->GetClass()->FindPropertyByName(TEXT("DefaultKeyMappings"));
    if (DefaultKeyMappingsProp)
    {
        void* StructPtr = DefaultKeyMappingsProp->ContainerPtrToValuePtr<void>(IMC);
        // Find the Mappings array inside the struct
        FStructProperty* StructProp = CastField<FStructProperty>(DefaultKeyMappingsProp);
        if (StructProp)
        {
            FProperty* MappingsArrayProp = StructProp->Struct->FindPropertyByName(TEXT("Mappings"));
            FArrayProperty* ArrayProp = CastField<FArrayProperty>(MappingsArrayProp);
            if (ArrayProp)
            {
                FScriptArrayHelper ArrayHelper(ArrayProp, ArrayProp->ContainerPtrToValuePtr<void>(StructPtr));
                int32 NewIndex = ArrayHelper.AddValue();

                // Copy our mapping struct into the array element
                FStructProperty* InnerStructProp = CastField<FStructProperty>(ArrayProp->Inner);
                if (InnerStructProp)
                {
                    void* ElementPtr = ArrayHelper.GetRawPtr(NewIndex);
                    FEnhancedActionKeyMapping* MappingPtr = reinterpret_cast<FEnhancedActionKeyMapping*>(ElementPtr);
                    *MappingPtr = NewMapping;
                }

                UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Added mapping %s → %s to %s"), *InputActionPath, *Key, *MappingContextPath);
            }
        }
    }

    IMC->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLIBlueprintLibrary::AddEnhancedInputActionEvent(const FString& BlueprintPath, const FString& InputActionPath, int32 PosX, int32 PosY)
{
    UBlueprint* Blueprint = LoadBlueprintAsset(BlueprintPath);
    if (!Blueprint)
    {
        return UCLI_FAIL("Could not load blueprint %s", *BlueprintPath)
            .Hint("Use FindAssets with ClassFilter=Blueprint to find valid blueprint paths");
    }

    UInputAction* IA = LoadObject<UInputAction>(nullptr, *InputActionPath);
    if (!IA)
    {
        return UCLI_FAIL("Could not load InputAction %s", *InputActionPath)
            .Hint("Use FindAssets with ClassFilter=InputAction to find valid input action paths, or create one with CreateInputAction");
    }

    UEdGraph* EventGraph = GetEventGraph(Blueprint);
    if (!EventGraph)
    {
        return UCLI_FAIL("Could not find event graph in %s", *BlueprintPath)
            .Hint("Ensure the blueprint is an Actor-based blueprint with an event graph");
    }

    UK2Node_EnhancedInputAction* InputNode = NewObject<UK2Node_EnhancedInputAction>(EventGraph);
    InputNode->InputAction = IA;
    InputNode->CreateNewGuid();
    InputNode->PostPlacedNewNode();
    InputNode->AllocateDefaultPins();
    InputNode->NodePosX = PosX;
    InputNode->NodePosY = PosY;

    EventGraph->AddNode(InputNode, false, false);

    Blueprint->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsModified(Blueprint);

    return UCLI_OK(InputNode->NodeGuid.ToString());
}
