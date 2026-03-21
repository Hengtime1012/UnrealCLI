#include "Animation/UCLIAnimationLibrary.h"

#include "PoseSearch/PoseSearchSchema.h"
#include "Animation/AnimMontage.h"
#include "Animation/AnimSequence.h"
#include "Animation/AnimComposite.h"
#include "Animation/AnimNotifies/AnimNotify.h"
#include "Animation/AnimNotifies/AnimNotifyState.h"
#include "Animation/BlendSpace.h"
#include "Animation/BlendSpace1D.h"
#include "Animation/Skeleton.h"
#include "Animation/AnimBlueprintGeneratedClass.h"
#include "Animation/AnimBlueprint.h"
#include "Animation/PoseAsset.h"
#include "Animation/AnimationAsset.h"
#include "AnimationGraph.h"
#include "AnimGraphNode_StateMachine.h"
#include "AnimationStateMachineGraph.h"
#include "AnimationStateMachineSchema.h"
#include "AnimStateNode.h"
#include "AnimStateTransitionNode.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Dom/JsonObject.h"
#include "Factories/AnimBlueprintFactory.h"
#include "PoseSearch/PoseSearchDatabase.h"
#include "PoseSearch/PoseSearchFeatureChannel_Pose.h"
#include "PoseSearch/PoseSearchFeatureChannel_Trajectory.h"
#include "PoseSearch/PoseSearchFeatureChannel_Padding.h"
#include "PoseSearch/PoseSearchFeatureChannel_Distance.h"
#include "PoseSearch/PoseSearchFeatureChannel_TimeToEvent.h"
#include "PoseSearchDatabaseFactory.h"
#include "AnimGraphNode_MotionMatching.h"
#include "UCLIResponse.h"

FString UUCLIAnimationLibrary::CreateAnimMontage(const FString& SkeletonPath, const FString& PackagePath, const FString& Name)
{
    USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
    if (!Skeleton)
    {
        return UCLI_FAIL("Could not load skeleton %s", *SkeletonPath)
            .Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UAnimMontage* Montage = NewObject<UAnimMontage>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!Montage)
    {
        return UCLI_FAIL("Failed to create anim montage %s", *Name)
            .Hint("Try a different name — the name may conflict with an existing asset");
    }

    Montage->SetSkeleton(Skeleton);

    FAssetRegistryModule::AssetCreated(Montage);
    Montage->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, Montage, *PackageFileName, SaveArgs);

    return UCLI_OK(Montage->GetPathName());
}

bool UUCLIAnimationLibrary::AddMontageSection(const FString& MontagePath, const FString& SectionName, float StartTime)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    // Check if section already exists
    int32 ExistingIdx = Montage->GetSectionIndex(FName(*SectionName));
    if (ExistingIdx != INDEX_NONE)
    {
        return UCLI_BOOL_FAIL("Section %s already exists in montage %s", *SectionName, *MontagePath)
            .Hint("Use ListMontageSections to see existing sections, or use a different section name");
    }

    // Add a composite section
    int32 NewSectionIdx = Montage->CompositeSections.Num();
    FCompositeSection NewSection;
    NewSection.SectionName = FName(*SectionName);
    NewSection.SetTime(StartTime);
    Montage->CompositeSections.Add(NewSection);

    Montage->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLIAnimationLibrary::CreateBlendSpace1D(const FString& SkeletonPath, const FString& PackagePath, const FString& Name)
{
    USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
    if (!Skeleton)
    {
        return UCLI_FAIL("Could not load skeleton %s", *SkeletonPath)
            .Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UBlendSpace1D* BlendSpace = NewObject<UBlendSpace1D>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!BlendSpace)
    {
        return UCLI_FAIL("Failed to create blend space 1D %s", *Name)
            .Hint("Try a different name — the name may conflict with an existing asset");
    }

    BlendSpace->SetSkeleton(Skeleton);

    FAssetRegistryModule::AssetCreated(BlendSpace);
    BlendSpace->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, BlendSpace, *PackageFileName, SaveArgs);

    return UCLI_OK(BlendSpace->GetPathName());
}

FString UUCLIAnimationLibrary::CreateBlendSpace(const FString& SkeletonPath, const FString& PackagePath, const FString& Name)
{
    USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
    if (!Skeleton)
    {
        return UCLI_FAIL("Could not load skeleton %s", *SkeletonPath)
            .Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UBlendSpace* BlendSpace = NewObject<UBlendSpace>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!BlendSpace)
    {
        return UCLI_FAIL("Failed to create blend space %s", *Name)
            .Hint("Try a different name — the name may conflict with an existing asset");
    }

    BlendSpace->SetSkeleton(Skeleton);

    FAssetRegistryModule::AssetCreated(BlendSpace);
    BlendSpace->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, BlendSpace, *PackageFileName, SaveArgs);

    return UCLI_OK(BlendSpace->GetPathName());
}

bool UUCLIAnimationLibrary::AddBlendSpaceSample(const FString& BlendSpacePath, const FString& AnimSequencePath, float X, float Y)
{
    UBlendSpace* BlendSpace2D = LoadObject<UBlendSpace>(nullptr, *BlendSpacePath);
    UBlendSpace1D* BlendSpace1D = LoadObject<UBlendSpace1D>(nullptr, *BlendSpacePath);

    UAnimSequence* AnimSequence = LoadObject<UAnimSequence>(nullptr, *AnimSequencePath);
    if (!AnimSequence)
    {
        return UCLI_BOOL_FAIL("Could not load anim sequence %s", *AnimSequencePath)
            .Hint("Use FindAssets with ClassFilter=AnimSequence to find valid animation sequences");
    }

    if (BlendSpace2D)
    {
        BlendSpace2D->AddSample(AnimSequence, FVector(X, Y, 0.0f));
        BlendSpace2D->ValidateSampleData();
        BlendSpace2D->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }
    else if (BlendSpace1D)
    {
        BlendSpace1D->AddSample(AnimSequence, FVector(X, 0.0f, 0.0f));
        BlendSpace1D->ValidateSampleData();
        BlendSpace1D->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    return UCLI_BOOL_FAIL("Could not load blend space %s", *BlendSpacePath)
        .Hint("Use FindAssets with ClassFilter=BlendSpace to find valid blend space paths");
}

bool UUCLIAnimationLibrary::SetAnimProperty(const FString& AnimAssetPath, const FString& PropertyName, const FString& ValueJson)
{
    UObject* AnimAsset = LoadObject<UObject>(nullptr, *AnimAssetPath);
    if (!AnimAsset)
    {
        return UCLI_BOOL_FAIL("Could not load anim asset %s", *AnimAssetPath)
            .Hint("Use FindAssets to find valid animation asset paths");
    }

    // Try to set property via reflection
    FProperty* Property = AnimAsset->GetClass()->FindPropertyByName(FName(*PropertyName));
    if (!Property)
    {
        return UCLI_BOOL_FAIL("Property %s not found on %s", *PropertyName, *AnimAssetPath)
            .Hint("Use DescribeObject to discover available properties on this asset");
    }

    // Parse the JSON value
    FString ValueStr = ValueJson;

    // Try to parse as JSON and extract value
    TSharedPtr<FJsonObject> JsonObject;
    TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(ValueJson);
    if (FJsonSerializer::Deserialize(Reader, JsonObject) && JsonObject.IsValid())
    {
        if (JsonObject->HasField(TEXT("Value")))
        {
            ValueStr = JsonObject->GetStringField(TEXT("Value"));
        }
    }

    AnimAsset->PreEditChange(Property);

    bool bResult = Property->ImportText_Direct(*ValueStr, Property->ContainerPtrToValuePtr<void>(AnimAsset), AnimAsset, PPF_None) != nullptr;

    FPropertyChangedEvent ChangedEvent(Property);
    AnimAsset->PostEditChangeProperty(ChangedEvent);

    if (bResult)
    {
        AnimAsset->MarkPackageDirty();
    }

    return bResult;
}

// ---- NEW FUNCTIONS ----

bool UUCLIAnimationLibrary::AddAnimNotify(const FString& MontagePath, const FString& NotifyName, float Time)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    // Try to find a notify class by name
    FString NotifyClassName = FString::Printf(TEXT("AnimNotify_%s"), *NotifyName);
    UClass* NotifyClass = FindObject<UClass>(nullptr, *NotifyClassName);
    if (!NotifyClass)
    {
        // Try with full path
        for (TObjectIterator<UClass> It; It; ++It)
        {
            if (It->GetName() == NotifyClassName && It->IsChildOf(UAnimNotify::StaticClass()))
            {
                NotifyClass = *It;
                break;
            }
        }
    }

    FAnimNotifyEvent NewEvent;
    NewEvent.NotifyName = FName(*NotifyName);
    NewEvent.SetTime(Time);
    NewEvent.TriggerTimeOffset = 0.0f;

    if (NotifyClass && NotifyClass->IsChildOf(UAnimNotify::StaticClass()))
    {
        NewEvent.Notify = NewObject<UAnimNotify>(Montage, NotifyClass);
    }

    Montage->Notifies.Add(NewEvent);
    Montage->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::AddAnimNotifyState(const FString& MontagePath, const FString& NotifyStateName, float StartTime, float EndTime)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    // Try to find a notify state class by name
    FString NotifyStateClassName = FString::Printf(TEXT("AnimNotifyState_%s"), *NotifyStateName);
    UClass* NotifyStateClass = nullptr;
    for (TObjectIterator<UClass> It; It; ++It)
    {
        if (It->GetName() == NotifyStateClassName && It->IsChildOf(UAnimNotifyState::StaticClass()))
        {
            NotifyStateClass = *It;
            break;
        }
    }

    FAnimNotifyEvent NewEvent;
    NewEvent.NotifyName = FName(*NotifyStateName);
    NewEvent.SetTime(StartTime);
    NewEvent.SetDuration(EndTime - StartTime);
    NewEvent.TriggerTimeOffset = 0.0f;

    if (NotifyStateClass && NotifyStateClass->IsChildOf(UAnimNotifyState::StaticClass()))
    {
        NewEvent.NotifyStateClass = NewObject<UAnimNotifyState>(Montage, NotifyStateClass);
    }

    Montage->Notifies.Add(NewEvent);
    Montage->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::RemoveAnimNotify(const FString& MontagePath, const FString& NotifyName)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    FName NotifyFName(*NotifyName);
    bool bFound = false;

    for (int32 i = Montage->Notifies.Num() - 1; i >= 0; --i)
    {
        if (Montage->Notifies[i].NotifyName == NotifyFName)
        {
            Montage->Notifies.RemoveAt(i);
            bFound = true;
        }
    }

    if (bFound)
    {
        Montage->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    return UCLI_BOOL_FAIL("Notify %s not found in montage %s", *NotifyName, *MontagePath)
        .Hint("Use ListMontageSections to inspect the montage, or check the notify name spelling");
}

bool UUCLIAnimationLibrary::SetMontageSlot(const FString& MontagePath, const FString& SlotName)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    if (Montage->SlotAnimTracks.Num() > 0)
    {
        Montage->SlotAnimTracks[0].SlotName = FName(*SlotName);
    }
    else
    {
        FSlotAnimationTrack NewTrack;
        NewTrack.SlotName = FName(*SlotName);
        Montage->SlotAnimTracks.Add(NewTrack);
    }

    Montage->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::AddMontageBlendIn(const FString& MontagePath, float BlendInTime)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    Montage->BlendIn.SetBlendTime(BlendInTime);
    Montage->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::AddMontageBlendOut(const FString& MontagePath, float BlendOutTime)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    Montage->BlendOut.SetBlendTime(BlendOutTime);
    Montage->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLIAnimationLibrary::CreateAnimBlueprintAsset(const FString& SkeletonPath, const FString& PackagePath, const FString& Name)
{
    USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
    if (!Skeleton)
    {
        return UCLI_FAIL("Could not load skeleton %s", *SkeletonPath)
            .Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
    }

    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();

    UAnimBlueprintFactory* Factory = NewObject<UAnimBlueprintFactory>();
    Factory->TargetSkeleton = Skeleton;

    UObject* NewAsset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), UAnimBlueprint::StaticClass(), Factory);
    if (!NewAsset)
    {
        return UCLI_FAIL("Failed to create AnimBlueprint %s", *Name)
            .Hint("Ensure the PackagePath starts with /Game/ and the name is unique");
    }

    return UCLI_OK(NewAsset->GetPathName());
}

FString UUCLIAnimationLibrary::AddAnimBPState(const FString& AnimBPPath, const FString& StateName, const FString& AnimAssetPath, int32 PosX, int32 PosY)
{
    UAnimBlueprint* AnimBP = LoadObject<UAnimBlueprint>(nullptr, *AnimBPPath);
    if (!AnimBP)
    {
        return UCLI_FAIL("Could not load AnimBlueprint %s", *AnimBPPath)
            .Hint("Use FindAssets with ClassFilter=AnimBlueprint to find valid AnimBlueprint paths");
    }

    // Find the state machine graph
    UAnimationStateMachineGraph* StateMachineGraph = nullptr;
    TArray<UEdGraph*> AllGraphs;
    AnimBP->GetAllGraphs(AllGraphs);

    for (UEdGraph* Graph : AllGraphs)
    {
        UAnimationStateMachineGraph* SMGraph = Cast<UAnimationStateMachineGraph>(Graph);
        if (SMGraph)
        {
            StateMachineGraph = SMGraph;
            break;
        }
    }

    if (!StateMachineGraph)
    {
        return UCLI_FAIL("Could not find state machine graph in %s", *AnimBPPath)
            .Hint("Ensure the AnimBlueprint has a state machine — it may need to be created with CreateAnimBlueprintAsset first");
    }

    // Create a new state node
    UAnimStateNode* StateNode = NewObject<UAnimStateNode>(StateMachineGraph);
    StateNode->CreateNewGuid();
    StateNode->NodePosX = PosX;
    StateNode->NodePosY = PosY;
    StateNode->PostPlacedNewNode();
    StateNode->AllocateDefaultPins();

    // Set the state name via the bound graph
    if (StateNode->BoundGraph)
    {
        StateNode->BoundGraph->Rename(*StateName);
    }

    StateMachineGraph->AddNode(StateNode, false, false);

    AnimBP->MarkPackageDirty();

    return UCLI_OK(StateNode->NodeGuid.ToString());
}

FString UUCLIAnimationLibrary::AddAnimBPTransition(const FString& AnimBPPath, const FString& FromState, const FString& ToState)
{
    UAnimBlueprint* AnimBP = LoadObject<UAnimBlueprint>(nullptr, *AnimBPPath);
    if (!AnimBP)
    {
        return UCLI_FAIL("Could not load AnimBlueprint %s", *AnimBPPath)
            .Hint("Use FindAssets with ClassFilter=AnimBlueprint to find valid AnimBlueprint paths");
    }

    // Find the state machine graph
    UAnimationStateMachineGraph* StateMachineGraph = nullptr;
    TArray<UEdGraph*> AllGraphs;
    AnimBP->GetAllGraphs(AllGraphs);

    for (UEdGraph* Graph : AllGraphs)
    {
        UAnimationStateMachineGraph* SMGraph = Cast<UAnimationStateMachineGraph>(Graph);
        if (SMGraph)
        {
            StateMachineGraph = SMGraph;
            break;
        }
    }

    if (!StateMachineGraph)
    {
        return UCLI_FAIL("Could not find state machine graph in %s", *AnimBPPath)
            .Hint("Ensure the AnimBlueprint has a state machine — it may need to be created with CreateAnimBlueprintAsset first");
    }

    // Find source and target state nodes
    UAnimStateNode* FromNode = nullptr;
    UAnimStateNode* ToNode = nullptr;

    for (UEdGraphNode* Node : StateMachineGraph->Nodes)
    {
        UAnimStateNode* StateNode = Cast<UAnimStateNode>(Node);
        if (StateNode)
        {
            if (StateNode->BoundGraph && StateNode->BoundGraph->GetName() == FromState)
            {
                FromNode = StateNode;
            }
            if (StateNode->BoundGraph && StateNode->BoundGraph->GetName() == ToState)
            {
                ToNode = StateNode;
            }
        }
    }

    if (!FromNode || !ToNode)
    {
        return UCLI_FAIL("Could not find states '%s' and/or '%s' in AnimBP %s", *FromState, *ToState, *AnimBPPath)
            .Hint("Use AddAnimBPState to create states first, then reference them by name");
    }

    // Create the transition node
    UAnimStateTransitionNode* TransitionNode = NewObject<UAnimStateTransitionNode>(StateMachineGraph);
    TransitionNode->CreateNewGuid();
    TransitionNode->PostPlacedNewNode();
    TransitionNode->AllocateDefaultPins();

    StateMachineGraph->AddNode(TransitionNode, false, false);

    // Connect the pins
    UEdGraphPin* FromOutputPin = nullptr;
    UEdGraphPin* ToInputPin = nullptr;
    UEdGraphPin* TransInputPin = nullptr;
    UEdGraphPin* TransOutputPin = nullptr;

    for (UEdGraphPin* Pin : FromNode->Pins)
    {
        if (Pin->Direction == EGPD_Output)
        {
            FromOutputPin = Pin;
            break;
        }
    }

    for (UEdGraphPin* Pin : ToNode->Pins)
    {
        if (Pin->Direction == EGPD_Input)
        {
            ToInputPin = Pin;
            break;
        }
    }

    for (UEdGraphPin* Pin : TransitionNode->Pins)
    {
        if (Pin->Direction == EGPD_Input)
        {
            TransInputPin = Pin;
        }
        else if (Pin->Direction == EGPD_Output)
        {
            TransOutputPin = Pin;
        }
    }

    if (FromOutputPin && TransInputPin)
    {
        FromOutputPin->MakeLinkTo(TransInputPin);
    }
    if (TransOutputPin && ToInputPin)
    {
        TransOutputPin->MakeLinkTo(ToInputPin);
    }

    AnimBP->MarkPackageDirty();

    return UCLI_OK(TransitionNode->NodeGuid.ToString());
}

bool UUCLIAnimationLibrary::SetAnimCurve(const FString& AnimAssetPath, const FString& CurveName, const FString& CurveType)
{
    UAnimSequence* AnimSequence = LoadObject<UAnimSequence>(nullptr, *AnimAssetPath);
    if (!AnimSequence)
    {
        return UCLI_BOOL_FAIL("Could not load anim sequence %s", *AnimAssetPath)
            .Hint("Use FindAssets with ClassFilter=AnimSequence to find valid animation sequences");
    }

    USkeleton* Skeleton = AnimSequence->GetSkeleton();
    if (!Skeleton)
    {
        return UCLI_BOOL_FAIL("Animation %s has no skeleton", *AnimAssetPath)
            .Hint("The animation sequence must be associated with a skeleton. Reimport or recreate the animation with a valid skeleton");
    }

    FName CurveFName(*CurveName);
    FSmartName SmartName;

    // Add curve name to skeleton
    Skeleton->AddCurveMetaData(CurveFName);

    if (CurveType.Equals(TEXT("float"), ESearchCase::IgnoreCase))
    {
        // Add a float curve
        IAnimationDataController& Controller = AnimSequence->GetController();
        FAnimationCurveIdentifier CurveId(CurveFName, ERawCurveTrackTypes::RCT_Float);
        Controller.AddCurve(CurveId);
    }
    else if (CurveType.Equals(TEXT("vector"), ESearchCase::IgnoreCase))
    {
        IAnimationDataController& Controller = AnimSequence->GetController();
        FAnimationCurveIdentifier CurveId(CurveFName, ERawCurveTrackTypes::RCT_Vector);
        Controller.AddCurve(CurveId);
    }
    else
    {
        return UCLI_BOOL_FAIL("Unknown curve type '%s' (expected 'float' or 'vector')", *CurveType)
            .Hint("Valid curve types are: float, vector");
    }

    AnimSequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLIAnimationLibrary::AddAnimComposite(const FString& SkeletonPath, const FString& PackagePath, const FString& Name)
{
    USkeleton* Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
    if (!Skeleton)
    {
        return UCLI_FAIL("Could not load skeleton %s", *SkeletonPath)
            .Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UAnimComposite* Composite = NewObject<UAnimComposite>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!Composite)
    {
        return UCLI_FAIL("Failed to create anim composite %s", *Name)
            .Hint("Try a different name — the name may conflict with an existing asset");
    }

    Composite->SetSkeleton(Skeleton);

    FAssetRegistryModule::AssetCreated(Composite);
    Composite->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, Composite, *PackageFileName, SaveArgs);

    return UCLI_OK(Composite->GetPathName());
}

bool UUCLIAnimationLibrary::SetBlendSpaceAxis(const FString& BlendSpacePath, const FString& Axis, const FString& Label, float Min, float Max)
{
    UBlendSpace* BlendSpace2D = LoadObject<UBlendSpace>(nullptr, *BlendSpacePath);
    UBlendSpace1D* BlendSpace1D = LoadObject<UBlendSpace1D>(nullptr, *BlendSpacePath);

    UObject* BlendSpaceObj = BlendSpace2D ? (UObject*)BlendSpace2D : (UObject*)BlendSpace1D;
    if (!BlendSpaceObj)
    {
        return UCLI_BOOL_FAIL("Could not load blend space %s", *BlendSpacePath)
            .Hint("Use FindAssets with ClassFilter=BlendSpace to find valid blend space paths");
    }

    FString PropertyPrefix;
    if (Axis.Equals(TEXT("X"), ESearchCase::IgnoreCase))
    {
        PropertyPrefix = TEXT("BlendParameters[0]");
    }
    else if (Axis.Equals(TEXT("Y"), ESearchCase::IgnoreCase))
    {
        PropertyPrefix = TEXT("BlendParameters[1]");
    }
    else
    {
        return UCLI_BOOL_FAIL("Unknown axis '%s' (expected X or Y)", *Axis)
            .Hint("Valid axis values are: X, Y");
    }

    // BlendParameters is protected in UE 5.7 with no public setter.
    // Use the public GetBlendParameter() for read access and modify via pointer cast.
    UObject* TargetObj = BlendSpace2D ? (UObject*)BlendSpace2D : (UObject*)BlendSpace1D;
    int32 AxisIdx = Axis.Equals(TEXT("X"), ESearchCase::IgnoreCase) ? 0 : 1;

    if (BlendSpace2D)
    {
        const FBlendParameter& ParamRef = BlendSpace2D->GetBlendParameter(AxisIdx);
        FBlendParameter& Param = const_cast<FBlendParameter&>(ParamRef);
        Param.DisplayName = Label;
        Param.Min = Min;
        Param.Max = Max;
        BlendSpace2D->MarkPackageDirty();
    }
    else if (BlendSpace1D)
    {
        const FBlendParameter& ParamRef = BlendSpace1D->GetBlendParameter(0);
        FBlendParameter& Param = const_cast<FBlendParameter&>(ParamRef);
        Param.DisplayName = Label;
        Param.Min = Min;
        Param.Max = Max;
        BlendSpace1D->MarkPackageDirty();
    }

    return UCLI_BOOL_OK();
}

FString UUCLIAnimationLibrary::CreatePoseAsset(const FString& AnimAssetPath, const FString& PackagePath, const FString& Name)
{
    UAnimSequence* SourceAnim = LoadObject<UAnimSequence>(nullptr, *AnimAssetPath);
    if (!SourceAnim)
    {
        return UCLI_FAIL("Could not load anim sequence %s", *AnimAssetPath)
            .Hint("Use FindAssets with ClassFilter=AnimSequence to find valid animation sequences");
    }

    USkeleton* Skeleton = SourceAnim->GetSkeleton();
    if (!Skeleton)
    {
        return UCLI_FAIL("Source animation %s has no skeleton", *AnimAssetPath)
            .Hint("The animation sequence must be associated with a skeleton. Reimport or recreate the animation with a valid skeleton");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UPoseAsset* PoseAsset = NewObject<UPoseAsset>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (!PoseAsset)
    {
        return UCLI_FAIL("Failed to create pose asset %s", *Name)
            .Hint("Try a different name — the name may conflict with an existing asset");
    }

    PoseAsset->SetSkeleton(Skeleton);

    FAssetRegistryModule::AssetCreated(PoseAsset);
    PoseAsset->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, PoseAsset, *PackageFileName, SaveArgs);

    return UCLI_OK(PoseAsset->GetPathName());
}

bool UUCLIAnimationLibrary::SetMontageSection(const FString& MontagePath, const FString& SectionName, const FString& NextSectionName)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    int32 SectionIdx = Montage->GetSectionIndex(FName(*SectionName));
    if (SectionIdx == INDEX_NONE)
    {
        return UCLI_BOOL_FAIL("Section %s not found in montage %s", *SectionName, *MontagePath)
            .Hint("Use ListMontageSections to see existing sections");
    }

    int32 NextSectionIdx = Montage->GetSectionIndex(FName(*NextSectionName));
    if (NextSectionIdx == INDEX_NONE)
    {
        return UCLI_BOOL_FAIL("Next section %s not found in montage %s", *NextSectionName, *MontagePath)
            .Hint("Use ListMontageSections to see existing sections, or add the section with AddMontageSection first");
    }

    Montage->CompositeSections[SectionIdx].NextSectionName = FName(*NextSectionName);

    Montage->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

// ── Pose Search Schema ──────────────────────────────────────────────────────

FString UUCLIAnimationLibrary::CreatePoseSearchSchema(const FString& SkeletonPath, const FString& PackagePath, const FString& Name)
{
    USkeleton* Skeleton = nullptr;
    if (!SkeletonPath.IsEmpty())
    {
        Skeleton = LoadObject<USkeleton>(nullptr, *SkeletonPath);
    }

    // Use IAssetTools to create via the PoseSearchSchema factory
    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();

    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* SchemaFactory = nullptr;
    for (UFactory* Factory : Factories)
    {
        if (Factory && Factory->GetSupportedClass() && Factory->GetSupportedClass()->GetName() == TEXT("PoseSearchSchema"))
        {
            SchemaFactory = Factory;
            break;
        }
    }

    if (!SchemaFactory)
    {
        // Fallback: create directly as a UDataAsset derivative
        FString FullPath = UCLISanitizePath(PackagePath) / Name;
        UPackage* Package = CreatePackage(*FullPath);
        if (!Package)
        {
            return UCLI_FAIL("Failed to create package %s", *FullPath)
                .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
        }

        UPoseSearchSchema* Schema = NewObject<UPoseSearchSchema>(Package, FName(*Name), RF_Public | RF_Standalone);
        if (!Schema)
        {
            return UCLI_FAIL("Failed to create PoseSearchSchema %s", *Name)
                .Hint("Ensure the PoseSearch plugin is enabled in your project");
        }

        FAssetRegistryModule::AssetCreated(Schema);
        Schema->MarkPackageDirty();

        FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
        FSavePackageArgs SaveArgs;
        SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
        UPackage::SavePackage(Package, Schema, *PackageFileName, SaveArgs);

        return UCLI_OK(Schema->GetPathName());
    }

    // If we have the skeleton, try setting it on the factory
    if (Skeleton)
    {
        FProperty* SkeletonProp = SchemaFactory->GetClass()->FindPropertyByName(FName(TEXT("TargetSkeleton")));
        if (SkeletonProp)
        {
            FObjectProperty* ObjProp = CastField<FObjectProperty>(SkeletonProp);
            if (ObjProp)
            {
                ObjProp->SetObjectPropertyValue(SkeletonProp->ContainerPtrToValuePtr<void>(SchemaFactory), Skeleton);
            }
        }
    }

    UObject* NewAsset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), nullptr, SchemaFactory);
    if (!NewAsset)
    {
        return UCLI_FAIL("Failed to create PoseSearchSchema %s via factory", *Name)
            .Hint("Ensure the PoseSearch plugin is enabled and the PackagePath starts with /Game/");
    }

    return UCLI_OK(NewAsset->GetPathName());
}

bool UUCLIAnimationLibrary::SetPoseSearchSchemaSampleRate(const FString& SchemaPath, int32 SampleRate)
{
    UPoseSearchSchema* Schema = LoadObject<UPoseSearchSchema>(nullptr, *SchemaPath);
    if (!Schema)
    {
        return UCLI_BOOL_FAIL("Could not load PoseSearchSchema %s", *SchemaPath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchSchema to find valid schema paths");
    }

    Schema->SampleRate = FMath::Clamp(SampleRate, 1, 240);
    Schema->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::SetPoseSearchSchemaPreprocessor(const FString& SchemaPath, const FString& Preprocessor)
{
    UPoseSearchSchema* Schema = LoadObject<UPoseSearchSchema>(nullptr, *SchemaPath);
    if (!Schema)
    {
        return UCLI_BOOL_FAIL("Could not load PoseSearchSchema %s", *SchemaPath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchSchema to find valid schema paths");
    }

#if WITH_EDITORONLY_DATA
    if (Preprocessor.Equals(TEXT("None"), ESearchCase::IgnoreCase))
    {
        Schema->DataPreprocessor = EPoseSearchDataPreprocessor::None;
    }
    else if (Preprocessor.Equals(TEXT("Normalize"), ESearchCase::IgnoreCase))
    {
        Schema->DataPreprocessor = EPoseSearchDataPreprocessor::Normalize;
    }
    else if (Preprocessor.Equals(TEXT("NormalizeOnlyByDeviation"), ESearchCase::IgnoreCase))
    {
        Schema->DataPreprocessor = EPoseSearchDataPreprocessor::NormalizeOnlyByDeviation;
    }
    else if (Preprocessor.Equals(TEXT("NormalizeWithCommonSchema"), ESearchCase::IgnoreCase))
    {
        Schema->DataPreprocessor = EPoseSearchDataPreprocessor::NormalizeWithCommonSchema;
    }
    else
    {
        return UCLI_BOOL_FAIL("Unknown preprocessor '%s'", *Preprocessor)
            .Hint("Valid preprocessors are: None, Normalize, NormalizeOnlyByDeviation, NormalizeWithCommonSchema");
    }
#endif

    Schema->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::SetPoseSearchSchemaDataPadding(const FString& SchemaPath, bool bAddDataPadding)
{
    UPoseSearchSchema* Schema = LoadObject<UPoseSearchSchema>(nullptr, *SchemaPath);
    if (!Schema)
    {
        return UCLI_BOOL_FAIL("Could not load PoseSearchSchema %s", *SchemaPath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchSchema to find valid schema paths");
    }

    Schema->bAddDataPadding = bAddDataPadding;
    Schema->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

// ── Gap Analysis: Fine-grained operations ───────────────────────────────────

// -- Montage Section Operations --

bool UUCLIAnimationLibrary::RemoveMontageSection(const FString& MontagePath, const FString& SectionName)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    FName SectionFName(*SectionName);
    int32 SectionIdx = INDEX_NONE;
    for (int32 i = 0; i < Montage->CompositeSections.Num(); ++i)
    {
        if (Montage->CompositeSections[i].SectionName == SectionFName)
        {
            SectionIdx = i;
            break;
        }
    }

    if (SectionIdx == INDEX_NONE)
    {
        return UCLI_BOOL_FAIL("Section %s not found in montage %s", *SectionName, *MontagePath)
            .Hint("Use ListMontageSections to see existing sections");
    }

    Montage->CompositeSections.RemoveAt(SectionIdx);
    Montage->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::MoveMontageSection(const FString& MontagePath, const FString& SectionName, float NewStartTime)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    FName SectionFName(*SectionName);
    for (FCompositeSection& Section : Montage->CompositeSections)
    {
        if (Section.SectionName == SectionFName)
        {
            Section.SetTime(NewStartTime);
            Montage->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Section %s not found in montage %s", *SectionName, *MontagePath)
        .Hint("Use ListMontageSections to see existing sections");
}

float UUCLIAnimationLibrary::GetMontageSectionTime(const FString& MontagePath, const FString& SectionName)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Could not load montage %s"), *MontagePath);
        return -1.0f;
    }

    FName SectionFName(*SectionName);
    for (const FCompositeSection& Section : Montage->CompositeSections)
    {
        if (Section.SectionName == SectionFName)
        {
            return Section.GetTime();
        }
    }

    UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: Section %s not found in montage %s"), *SectionName, *MontagePath);
    return -1.0f;
}

bool UUCLIAnimationLibrary::SetMontageSectionTime(const FString& MontagePath, const FString& SectionName, float NewTime)
{
    return MoveMontageSection(MontagePath, SectionName, NewTime);
}

FString UUCLIAnimationLibrary::ListMontageSections(const FString& MontagePath)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    TArray<FString> Entries;
    for (const FCompositeSection& Section : Montage->CompositeSections)
    {
        Entries.Add(FString::Printf(TEXT("%s:%.4f"), *Section.SectionName.ToString(), Section.GetTime()));
    }

    return UCLI_OK(FString::Join(Entries, TEXT(",")));
}

// -- Montage Slot Operations --

bool UUCLIAnimationLibrary::CreateMontageSlot(const FString& MontagePath, const FString& SlotName)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    // Check if slot already exists
    FName SlotFName(*SlotName);
    for (const FSlotAnimationTrack& Track : Montage->SlotAnimTracks)
    {
        if (Track.SlotName == SlotFName)
        {
            return UCLI_BOOL_FAIL("Slot %s already exists in montage %s", *SlotName, *MontagePath)
                .Hint("Use ListMontageSlots to see existing slots, or use a different slot name");
        }
    }

    FSlotAnimationTrack NewTrack;
    NewTrack.SlotName = SlotFName;
    Montage->SlotAnimTracks.Add(NewTrack);

    Montage->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::RemoveMontageSlot(const FString& MontagePath, const FString& SlotName)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    FName SlotFName(*SlotName);
    for (int32 i = Montage->SlotAnimTracks.Num() - 1; i >= 0; --i)
    {
        if (Montage->SlotAnimTracks[i].SlotName == SlotFName)
        {
            Montage->SlotAnimTracks.RemoveAt(i);
            Montage->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Slot %s not found in montage %s", *SlotName, *MontagePath)
        .Hint("Use ListMontageSlots to see existing slots");
}

FString UUCLIAnimationLibrary::ListMontageSlots(const FString& MontagePath)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    TArray<FString> Names;
    for (const FSlotAnimationTrack& Track : Montage->SlotAnimTracks)
    {
        Names.Add(Track.SlotName.ToString());
    }

    return UCLI_OK(FString::Join(Names, TEXT(",")));
}

// -- Notify Positioning --

bool UUCLIAnimationLibrary::SetMontageNotifyTime(const FString& MontagePath, const FString& NotifyName, float NewTime)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    FName NotifyFName(*NotifyName);
    for (FAnimNotifyEvent& NotifyEvent : Montage->Notifies)
    {
        if (NotifyEvent.NotifyName == NotifyFName)
        {
            NotifyEvent.SetTime(NewTime);
            Montage->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Notify %s not found in montage %s", *NotifyName, *MontagePath)
        .Hint("Use AddAnimNotify to add the notify first, or check the notify name spelling");
}

float UUCLIAnimationLibrary::GetMontageNotifyTime(const FString& MontagePath, const FString& NotifyName)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Could not load montage %s"), *MontagePath);
        return -1.0f;
    }

    FName NotifyFName(*NotifyName);
    for (const FAnimNotifyEvent& NotifyEvent : Montage->Notifies)
    {
        if (NotifyEvent.NotifyName == NotifyFName)
        {
            return NotifyEvent.GetTime();
        }
    }

    UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: Notify %s not found in montage %s"), *NotifyName, *MontagePath);
    return -1.0f;
}

bool UUCLIAnimationLibrary::SetMontageNotifyStateDuration(const FString& MontagePath, const FString& NotifyName, float Duration)
{
    UAnimMontage* Montage = LoadObject<UAnimMontage>(nullptr, *MontagePath);
    if (!Montage)
    {
        return UCLI_BOOL_FAIL("Could not load montage %s", *MontagePath)
            .Hint("Check that the montage path includes the asset name after the dot, e.g. /Game/Anim/AM_Attack.AM_Attack");
    }

    FName NotifyFName(*NotifyName);
    for (FAnimNotifyEvent& NotifyEvent : Montage->Notifies)
    {
        if (NotifyEvent.NotifyName == NotifyFName)
        {
            NotifyEvent.SetDuration(Duration);
            Montage->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Notify state %s not found in montage %s", *NotifyName, *MontagePath)
        .Hint("Use AddAnimNotifyState to add the notify state first, or check the notify name spelling");
}

// -- Blend Space Sample Operations --

bool UUCLIAnimationLibrary::RemoveBlendSpaceSample(const FString& BlendSpacePath, int32 SampleIndex)
{
    UBlendSpace* BlendSpace2D = LoadObject<UBlendSpace>(nullptr, *BlendSpacePath);
    UBlendSpace1D* BlendSpace1D = LoadObject<UBlendSpace1D>(nullptr, *BlendSpacePath);

    if (BlendSpace2D)
    {
        if (SampleIndex < 0 || SampleIndex >= BlendSpace2D->GetBlendSamples().Num())
        {
            return UCLI_BOOL_FAIL("Sample index %d out of range for blend space %s (has %d samples)", SampleIndex, *BlendSpacePath, BlendSpace2D->GetBlendSamples().Num())
                .Hint("Use GetBlendSpaceSampleCount to check the number of samples before removing");
        }
        BlendSpace2D->DeleteSample(SampleIndex);
        BlendSpace2D->ValidateSampleData();
        BlendSpace2D->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }
    else if (BlendSpace1D)
    {
        if (SampleIndex < 0 || SampleIndex >= BlendSpace1D->GetBlendSamples().Num())
        {
            return UCLI_BOOL_FAIL("Sample index %d out of range for blend space %s (has %d samples)", SampleIndex, *BlendSpacePath, BlendSpace1D->GetBlendSamples().Num())
                .Hint("Use GetBlendSpaceSampleCount to check the number of samples before removing");
        }
        BlendSpace1D->DeleteSample(SampleIndex);
        BlendSpace1D->ValidateSampleData();
        BlendSpace1D->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    return UCLI_BOOL_FAIL("Could not load blend space %s", *BlendSpacePath)
        .Hint("Use FindAssets with ClassFilter=BlendSpace to find valid blend space paths");
}

bool UUCLIAnimationLibrary::MoveBlendSpaceSample(const FString& BlendSpacePath, int32 SampleIndex, float NewX, float NewY)
{
    UBlendSpace* BlendSpace2D = LoadObject<UBlendSpace>(nullptr, *BlendSpacePath);
    UBlendSpace1D* BlendSpace1D = LoadObject<UBlendSpace1D>(nullptr, *BlendSpacePath);

    if (BlendSpace2D)
    {
        if (SampleIndex < 0 || SampleIndex >= BlendSpace2D->GetBlendSamples().Num())
        {
            return UCLI_BOOL_FAIL("Sample index %d out of range for blend space %s", SampleIndex, *BlendSpacePath)
                .Hint("Use GetBlendSpaceSampleCount to check the number of samples");
        }
        BlendSpace2D->EditSampleValue(SampleIndex, FVector(NewX, NewY, 0.0f));
        BlendSpace2D->ValidateSampleData();
        BlendSpace2D->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }
    else if (BlendSpace1D)
    {
        if (SampleIndex < 0 || SampleIndex >= BlendSpace1D->GetBlendSamples().Num())
        {
            return UCLI_BOOL_FAIL("Sample index %d out of range for blend space %s", SampleIndex, *BlendSpacePath)
                .Hint("Use GetBlendSpaceSampleCount to check the number of samples");
        }
        BlendSpace1D->EditSampleValue(SampleIndex, FVector(NewX, 0.0f, 0.0f));
        BlendSpace1D->ValidateSampleData();
        BlendSpace1D->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    return UCLI_BOOL_FAIL("Could not load blend space %s", *BlendSpacePath)
        .Hint("Use FindAssets with ClassFilter=BlendSpace to find valid blend space paths");
}

bool UUCLIAnimationLibrary::ReplaceBlendSpaceSample(const FString& BlendSpacePath, int32 SampleIndex, const FString& NewAnimSequencePath)
{
    UAnimSequence* NewAnim = LoadObject<UAnimSequence>(nullptr, *NewAnimSequencePath);
    if (!NewAnim)
    {
        return UCLI_BOOL_FAIL("Could not load anim sequence %s", *NewAnimSequencePath)
            .Hint("Use FindAssets with ClassFilter=AnimSequence to find valid animation sequences");
    }

    UBlendSpace* BlendSpace2D = LoadObject<UBlendSpace>(nullptr, *BlendSpacePath);
    UBlendSpace1D* BlendSpace1D = LoadObject<UBlendSpace1D>(nullptr, *BlendSpacePath);

    if (BlendSpace2D)
    {
        const TArray<FBlendSample>& Samples = BlendSpace2D->GetBlendSamples();
        if (SampleIndex < 0 || SampleIndex >= Samples.Num())
        {
            return UCLI_BOOL_FAIL("Sample index %d out of range for blend space %s", SampleIndex, *BlendSpacePath)
                .Hint("Use GetBlendSpaceSampleCount to check the number of samples");
        }
        BlendSpace2D->ReplaceSampleAnimation(SampleIndex, NewAnim);
        BlendSpace2D->ValidateSampleData();
        BlendSpace2D->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }
    else if (BlendSpace1D)
    {
        const TArray<FBlendSample>& Samples = BlendSpace1D->GetBlendSamples();
        if (SampleIndex < 0 || SampleIndex >= Samples.Num())
        {
            return UCLI_BOOL_FAIL("Sample index %d out of range for blend space %s", SampleIndex, *BlendSpacePath)
                .Hint("Use GetBlendSpaceSampleCount to check the number of samples");
        }
        BlendSpace1D->ReplaceSampleAnimation(SampleIndex, NewAnim);
        BlendSpace1D->ValidateSampleData();
        BlendSpace1D->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    return UCLI_BOOL_FAIL("Could not load blend space %s", *BlendSpacePath)
        .Hint("Use FindAssets with ClassFilter=BlendSpace to find valid blend space paths");
}

int32 UUCLIAnimationLibrary::GetBlendSpaceSampleCount(const FString& BlendSpacePath)
{
    UBlendSpace* BlendSpace2D = LoadObject<UBlendSpace>(nullptr, *BlendSpacePath);
    UBlendSpace1D* BlendSpace1D = LoadObject<UBlendSpace1D>(nullptr, *BlendSpacePath);

    if (BlendSpace2D)
    {
        return BlendSpace2D->GetBlendSamples().Num();
    }
    else if (BlendSpace1D)
    {
        return BlendSpace1D->GetBlendSamples().Num();
    }

    UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Could not load blend space %s"), *BlendSpacePath);
    return -1;
}

FString UUCLIAnimationLibrary::GetBlendSpaceSampleInfo(const FString& BlendSpacePath, int32 SampleIndex)
{
    UBlendSpace* BlendSpace2D = LoadObject<UBlendSpace>(nullptr, *BlendSpacePath);
    UBlendSpace1D* BlendSpace1D = LoadObject<UBlendSpace1D>(nullptr, *BlendSpacePath);

    const TArray<FBlendSample>* SamplesPtr = nullptr;

    if (BlendSpace2D)
    {
        SamplesPtr = &BlendSpace2D->GetBlendSamples();
    }
    else if (BlendSpace1D)
    {
        SamplesPtr = &BlendSpace1D->GetBlendSamples();
    }

    if (!SamplesPtr)
    {
        return UCLI_FAIL("Could not load blend space %s", *BlendSpacePath)
            .Hint("Use FindAssets with ClassFilter=BlendSpace to find valid blend space paths");
    }

    if (SampleIndex < 0 || SampleIndex >= SamplesPtr->Num())
    {
        return UCLI_FAIL("Sample index %d out of range for blend space %s (has %d samples)", SampleIndex, *BlendSpacePath, SamplesPtr->Num())
            .Hint("Use GetBlendSpaceSampleCount to check the number of samples");
    }

    const FBlendSample& Sample = (*SamplesPtr)[SampleIndex];
    FString AnimPath = Sample.Animation ? Sample.Animation->GetPathName() : TEXT("None");
    FVector SampleValue = Sample.SampleValue;

    return UCLI_OK(FString::Printf(TEXT("{\"animation\":\"%s\",\"x\":%.4f,\"y\":%.4f}"),
        *AnimPath, SampleValue.X, SampleValue.Y));
}

// -- AnimBP State Machine Operations --

static UAnimationStateMachineGraph* FindStateMachineGraph(UAnimBlueprint* AnimBP)
{
    if (!AnimBP) return nullptr;

    TArray<UEdGraph*> AllGraphs;
    AnimBP->GetAllGraphs(AllGraphs);

    for (UEdGraph* Graph : AllGraphs)
    {
        UAnimationStateMachineGraph* SMGraph = Cast<UAnimationStateMachineGraph>(Graph);
        if (SMGraph)
        {
            return SMGraph;
        }
    }
    return nullptr;
}

static UEdGraphNode* FindNodeByGUID(UAnimationStateMachineGraph* Graph, const FString& GUIDStr)
{
    FGuid TargetGuid;
    FGuid::Parse(GUIDStr, TargetGuid);

    for (UEdGraphNode* Node : Graph->Nodes)
    {
        if (Node && Node->NodeGuid == TargetGuid)
        {
            return Node;
        }
    }
    return nullptr;
}

bool UUCLIAnimationLibrary::RemoveAnimBPState(const FString& AnimBPPath, const FString& StateGUID)
{
    UAnimBlueprint* AnimBP = LoadObject<UAnimBlueprint>(nullptr, *AnimBPPath);
    if (!AnimBP)
    {
        return UCLI_BOOL_FAIL("Could not load AnimBlueprint %s", *AnimBPPath)
            .Hint("Use FindAssets with ClassFilter=AnimBlueprint to find valid AnimBlueprint paths");
    }

    UAnimationStateMachineGraph* SMGraph = FindStateMachineGraph(AnimBP);
    if (!SMGraph)
    {
        return UCLI_BOOL_FAIL("Could not find state machine graph in %s", *AnimBPPath)
            .Hint("Ensure the AnimBlueprint has a state machine — it may need to be created with CreateAnimBlueprintAsset first");
    }

    UEdGraphNode* Node = FindNodeByGUID(SMGraph, StateGUID);
    UAnimStateNode* StateNode = Cast<UAnimStateNode>(Node);
    if (!StateNode)
    {
        return UCLI_BOOL_FAIL("State with GUID %s not found in AnimBP %s", *StateGUID, *AnimBPPath)
            .Hint("Use AddAnimBPState to create states and note the returned GUID");
    }

    // Break all pin connections
    for (UEdGraphPin* Pin : StateNode->Pins)
    {
        Pin->BreakAllPinLinks();
    }

    SMGraph->RemoveNode(StateNode);
    AnimBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::RenameAnimBPState(const FString& AnimBPPath, const FString& StateGUID, const FString& NewName)
{
    UAnimBlueprint* AnimBP = LoadObject<UAnimBlueprint>(nullptr, *AnimBPPath);
    if (!AnimBP)
    {
        return UCLI_BOOL_FAIL("Could not load AnimBlueprint %s", *AnimBPPath)
            .Hint("Use FindAssets with ClassFilter=AnimBlueprint to find valid AnimBlueprint paths");
    }

    UAnimationStateMachineGraph* SMGraph = FindStateMachineGraph(AnimBP);
    if (!SMGraph)
    {
        return UCLI_BOOL_FAIL("Could not find state machine graph in %s", *AnimBPPath)
            .Hint("Ensure the AnimBlueprint has a state machine — it may need to be created with CreateAnimBlueprintAsset first");
    }

    UEdGraphNode* Node = FindNodeByGUID(SMGraph, StateGUID);
    UAnimStateNode* StateNode = Cast<UAnimStateNode>(Node);
    if (!StateNode)
    {
        return UCLI_BOOL_FAIL("State with GUID %s not found in AnimBP %s", *StateGUID, *AnimBPPath)
            .Hint("Use AddAnimBPState to create states and note the returned GUID");
    }

    if (StateNode->BoundGraph)
    {
        StateNode->BoundGraph->Rename(*NewName);
    }

    AnimBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::MoveAnimBPState(const FString& AnimBPPath, const FString& StateGUID, int32 NewPosX, int32 NewPosY)
{
    UAnimBlueprint* AnimBP = LoadObject<UAnimBlueprint>(nullptr, *AnimBPPath);
    if (!AnimBP)
    {
        return UCLI_BOOL_FAIL("Could not load AnimBlueprint %s", *AnimBPPath)
            .Hint("Use FindAssets with ClassFilter=AnimBlueprint to find valid AnimBlueprint paths");
    }

    UAnimationStateMachineGraph* SMGraph = FindStateMachineGraph(AnimBP);
    if (!SMGraph)
    {
        return UCLI_BOOL_FAIL("Could not find state machine graph in %s", *AnimBPPath)
            .Hint("Ensure the AnimBlueprint has a state machine — it may need to be created with CreateAnimBlueprintAsset first");
    }

    UEdGraphNode* Node = FindNodeByGUID(SMGraph, StateGUID);
    if (!Node)
    {
        return UCLI_BOOL_FAIL("Node with GUID %s not found in AnimBP %s", *StateGUID, *AnimBPPath)
            .Hint("Use AddAnimBPState to create states and note the returned GUID");
    }

    Node->NodePosX = NewPosX;
    Node->NodePosY = NewPosY;

    AnimBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::RemoveAnimBPTransition(const FString& AnimBPPath, const FString& TransitionGUID)
{
    UAnimBlueprint* AnimBP = LoadObject<UAnimBlueprint>(nullptr, *AnimBPPath);
    if (!AnimBP)
    {
        return UCLI_BOOL_FAIL("Could not load AnimBlueprint %s", *AnimBPPath)
            .Hint("Use FindAssets with ClassFilter=AnimBlueprint to find valid AnimBlueprint paths");
    }

    UAnimationStateMachineGraph* SMGraph = FindStateMachineGraph(AnimBP);
    if (!SMGraph)
    {
        return UCLI_BOOL_FAIL("Could not find state machine graph in %s", *AnimBPPath)
            .Hint("Ensure the AnimBlueprint has a state machine — it may need to be created with CreateAnimBlueprintAsset first");
    }

    UEdGraphNode* Node = FindNodeByGUID(SMGraph, TransitionGUID);
    UAnimStateTransitionNode* TransitionNode = Cast<UAnimStateTransitionNode>(Node);
    if (!TransitionNode)
    {
        return UCLI_BOOL_FAIL("Transition with GUID %s not found in AnimBP %s", *TransitionGUID, *AnimBPPath)
            .Hint("Use AddAnimBPTransition to create transitions and note the returned GUID");
    }

    // Break all pin connections before removing
    for (UEdGraphPin* Pin : TransitionNode->Pins)
    {
        Pin->BreakAllPinLinks();
    }

    SMGraph->RemoveNode(TransitionNode);
    AnimBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

// -- Animation Curve Key Operations --

bool UUCLIAnimationLibrary::AddAnimCurveKey(const FString& AnimAssetPath, const FString& CurveName, float Time, float Value)
{
    UAnimSequence* AnimSequence = LoadObject<UAnimSequence>(nullptr, *AnimAssetPath);
    if (!AnimSequence)
    {
        return UCLI_BOOL_FAIL("Could not load anim sequence %s", *AnimAssetPath)
            .Hint("Use FindAssets with ClassFilter=AnimSequence to find valid animation sequences");
    }

    FName CurveFName(*CurveName);
    FAnimationCurveIdentifier CurveId(CurveFName, ERawCurveTrackTypes::RCT_Float);

    IAnimationDataController& Controller = AnimSequence->GetController();

    // Ensure the curve exists
    const FFloatCurve* ExistingCurve = AnimSequence->GetDataModel()->FindFloatCurve(CurveId);
    if (!ExistingCurve)
    {
        // Add curve first if it doesn't exist
        USkeleton* Skeleton = AnimSequence->GetSkeleton();
        if (Skeleton)
        {
            Skeleton->AddCurveMetaData(CurveFName);
        }
        Controller.AddCurve(CurveId);
    }

    Controller.SetCurveKey(CurveId, FRichCurveKey(Time, Value));

    AnimSequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::RemoveAnimCurveKey(const FString& AnimAssetPath, const FString& CurveName, float Time)
{
    UAnimSequence* AnimSequence = LoadObject<UAnimSequence>(nullptr, *AnimAssetPath);
    if (!AnimSequence)
    {
        return UCLI_BOOL_FAIL("Could not load anim sequence %s", *AnimAssetPath)
            .Hint("Use FindAssets with ClassFilter=AnimSequence to find valid animation sequences");
    }

    FName CurveFName(*CurveName);
    FAnimationCurveIdentifier CurveId(CurveFName, ERawCurveTrackTypes::RCT_Float);

    const FFloatCurve* ExistingCurve = AnimSequence->GetDataModel()->FindFloatCurve(CurveId);
    if (!ExistingCurve)
    {
        return UCLI_BOOL_FAIL("Curve %s not found on %s", *CurveName, *AnimAssetPath)
            .Hint("Use SetAnimCurve to create the curve first, then add keys with AddAnimCurveKey");
    }

    IAnimationDataController& Controller = AnimSequence->GetController();
    Controller.RemoveCurveKey(CurveId, Time);

    AnimSequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

// ---- POSE SEARCH DATABASE ----

FString UUCLIAnimationLibrary::CreatePoseSearchDatabase(const FString& PackagePath, const FString& Name, const FString& SchemaPath)
{
    UPoseSearchSchema* Schema = LoadObject<UPoseSearchSchema>(nullptr, *SchemaPath);
    if (!Schema)
    {
        return UCLI_FAIL("Could not load PoseSearchSchema %s", *SchemaPath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchSchema to find valid schema paths, or create one with CreatePoseSearchSchema");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UPoseSearchDatabase* Database = NewObject<UPoseSearchDatabase>(Package, *Name, RF_Public | RF_Standalone);
    if (!Database)
    {
        return UCLI_FAIL("Failed to create PoseSearchDatabase %s", *Name)
            .Hint("Ensure the PoseSearch plugin is enabled in your project");
    }

    Database->Schema = Schema;

    FAssetRegistryModule::AssetCreated(Database);
    Database->MarkPackageDirty();

    return UCLI_OK(Database->GetPathName());
}

bool UUCLIAnimationLibrary::AddAnimToPoseSearchDatabase(const FString& DatabasePath, const FString& AnimSequencePath)
{
    UPoseSearchDatabase* Database = LoadObject<UPoseSearchDatabase>(nullptr, *DatabasePath);
    if (!Database)
    {
        return UCLI_BOOL_FAIL("Could not load PoseSearchDatabase %s", *DatabasePath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchDatabase to find valid database paths");
    }

    UObject* AnimAsset = LoadObject<UObject>(nullptr, *AnimSequencePath);
    if (!AnimAsset)
    {
        return UCLI_BOOL_FAIL("Could not load animation asset %s", *AnimSequencePath)
            .Hint("Use FindAssets with ClassFilter=AnimSequence to find valid animation sequences");
    }

    FPoseSearchDatabaseAnimationAsset NewEntry;
    NewEntry.AnimAsset = AnimAsset;

    Database->AddAnimationAsset(NewEntry);
    Database->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::RemoveAnimFromPoseSearchDatabase(const FString& DatabasePath, const FString& AnimSequencePath)
{
    UPoseSearchDatabase* Database = LoadObject<UPoseSearchDatabase>(nullptr, *DatabasePath);
    if (!Database)
    {
        return UCLI_BOOL_FAIL("Could not load PoseSearchDatabase %s", *DatabasePath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchDatabase to find valid database paths");
    }

    UObject* AnimAsset = LoadObject<UObject>(nullptr, *AnimSequencePath);
    if (!AnimAsset)
    {
        return UCLI_BOOL_FAIL("Could not load animation asset %s", *AnimSequencePath)
            .Hint("Use FindAssets with ClassFilter=AnimSequence to find valid animation sequences");
    }

    int32 NumAssets = Database->GetNumAnimationAssets();
    for (int32 i = NumAssets - 1; i >= 0; --i)
    {
        UObject* Existing = Database->GetAnimationAsset(i);
        if (Existing == AnimAsset)
        {
            Database->RemoveAnimationAssetAt(i);
            Database->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Animation %s not found in database %s", *AnimSequencePath, *DatabasePath)
        .Hint("Use ListPoseSearchDatabaseAnims to see which animations are in the database");
}

FString UUCLIAnimationLibrary::ListPoseSearchDatabaseAnims(const FString& DatabasePath)
{
    UPoseSearchDatabase* Database = LoadObject<UPoseSearchDatabase>(nullptr, *DatabasePath);
    if (!Database)
    {
        return UCLI_FAIL("Could not load PoseSearchDatabase %s", *DatabasePath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchDatabase to find valid database paths");
    }

    FString Result;
    int32 NumAssets = Database->GetNumAnimationAssets();
    for (int32 i = 0; i < NumAssets; ++i)
    {
        UObject* AnimAsset = Database->GetAnimationAsset(i);
        if (AnimAsset)
        {
            if (!Result.IsEmpty())
            {
                Result += TEXT(",");
            }
            Result += AnimAsset->GetPathName();
        }
    }
    return UCLI_OK(Result);
}

bool UUCLIAnimationLibrary::SetPoseSearchDatabaseSchema(const FString& DatabasePath, const FString& SchemaPath)
{
    UPoseSearchDatabase* Database = LoadObject<UPoseSearchDatabase>(nullptr, *DatabasePath);
    if (!Database)
    {
        return UCLI_BOOL_FAIL("Could not load PoseSearchDatabase %s", *DatabasePath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchDatabase to find valid database paths");
    }

    UPoseSearchSchema* Schema = LoadObject<UPoseSearchSchema>(nullptr, *SchemaPath);
    if (!Schema)
    {
        return UCLI_BOOL_FAIL("Could not load PoseSearchSchema %s", *SchemaPath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchSchema to find valid schema paths, or create one with CreatePoseSearchSchema");
    }

    Database->Schema = Schema;
    Database->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIAnimationLibrary::AddSchemaChannel(const FString& SchemaPath, const FString& ChannelClass)
{
    UPoseSearchSchema* Schema = LoadObject<UPoseSearchSchema>(nullptr, *SchemaPath);
    if (!Schema)
    {
        return UCLI_BOOL_FAIL("Could not load PoseSearchSchema %s", *SchemaPath)
            .Hint("Use FindAssets with ClassFilter=PoseSearchSchema to find valid schema paths");
    }

    UPoseSearchFeatureChannel* Channel = nullptr;

    if (ChannelClass.Equals(TEXT("Pose"), ESearchCase::IgnoreCase))
    {
        Channel = NewObject<UPoseSearchFeatureChannel_Pose>(Schema);
    }
    else if (ChannelClass.Equals(TEXT("Trajectory"), ESearchCase::IgnoreCase))
    {
        Channel = NewObject<UPoseSearchFeatureChannel_Trajectory>(Schema);
    }
    else if (ChannelClass.Equals(TEXT("Padding"), ESearchCase::IgnoreCase))
    {
        Channel = NewObject<UPoseSearchFeatureChannel_Padding>(Schema);
    }
    else if (ChannelClass.Equals(TEXT("Distance"), ESearchCase::IgnoreCase))
    {
        Channel = NewObject<UPoseSearchFeatureChannel_Distance>(Schema);
    }
    else if (ChannelClass.Equals(TEXT("TimeToEvent"), ESearchCase::IgnoreCase))
    {
        Channel = NewObject<UPoseSearchFeatureChannel_TimeToEvent>(Schema);
    }
    else
    {
        return UCLI_BOOL_FAIL("Unknown channel class '%s'", *ChannelClass)
            .Hint("Valid channel classes are: Pose, Trajectory, Padding, Distance, TimeToEvent");
    }

    if (!Channel)
    {
        return UCLI_BOOL_FAIL("Failed to create channel of class %s", *ChannelClass)
            .Hint("Ensure the PoseSearch plugin is enabled in your project");
    }

    Schema->AddChannel(Channel);
    Schema->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

// ---- MOTION MATCHING NODE ----

FString UUCLIAnimationLibrary::AddMotionMatchingNode(const FString& AnimBPPath, const FString& StateName, const FString& DatabasePath, int32 PosX, int32 PosY)
{
    UAnimBlueprint* AnimBP = LoadObject<UAnimBlueprint>(nullptr, *AnimBPPath);
    if (!AnimBP)
    {
        return UCLI_FAIL("Could not load AnimBlueprint %s", *AnimBPPath)
            .Hint("Use FindAssets with ClassFilter=AnimBlueprint to find valid AnimBlueprint paths");
    }

    UPoseSearchDatabase* Database = nullptr;
    if (!DatabasePath.IsEmpty())
    {
        Database = LoadObject<UPoseSearchDatabase>(nullptr, *DatabasePath);
        if (!Database)
        {
            UE_LOG(LogTemp, Warning, TEXT("UCLIBridge: Could not load PoseSearchDatabase %s, creating node without database"), *DatabasePath);
        }
    }

    // Find the state machine graph
    UAnimationStateMachineGraph* SMGraph = FindStateMachineGraph(AnimBP);
    if (!SMGraph)
    {
        return UCLI_FAIL("Could not find state machine graph in %s", *AnimBPPath)
            .Hint("Ensure the AnimBlueprint has a state machine — it may need to be created with CreateAnimBlueprintAsset first");
    }

    // Find the state by name
    UAnimStateNode* TargetState = nullptr;
    for (UEdGraphNode* Node : SMGraph->Nodes)
    {
        UAnimStateNode* StateNode = Cast<UAnimStateNode>(Node);
        if (StateNode && StateNode->BoundGraph && StateNode->BoundGraph->GetName() == StateName)
        {
            TargetState = StateNode;
            break;
        }
    }

    if (!TargetState)
    {
        return UCLI_FAIL("State '%s' not found in AnimBP %s", *StateName, *AnimBPPath)
            .Hint("Use AddAnimBPState to create the state first, then add a motion matching node to it");
    }

    UEdGraph* StateGraph = TargetState->BoundGraph;
    if (!StateGraph)
    {
        return UCLI_FAIL("State '%s' has no bound graph", *StateName)
            .Hint("The state may be corrupted — try removing and re-adding it with RemoveAnimBPState and AddAnimBPState");
    }

    // Create the motion matching graph node
    UAnimGraphNode_MotionMatching* MMNode = NewObject<UAnimGraphNode_MotionMatching>(StateGraph);
    if (!MMNode)
    {
        return UCLI_FAIL("Failed to create MotionMatching node in state '%s'", *StateName)
            .Hint("Ensure the PoseSearch plugin is enabled in your project");
    }

    MMNode->CreateNewGuid();
    MMNode->PostPlacedNewNode();
    MMNode->AllocateDefaultPins();
    MMNode->NodePosX = PosX;
    MMNode->NodePosY = PosY;

    StateGraph->AddNode(MMNode, false, false);

    // Try to connect to the output node (AnimGraphNode_Root or result node)
    UEdGraphNode* ResultNode = nullptr;
    for (UEdGraphNode* ExistingNode : StateGraph->Nodes)
    {
        if (ExistingNode != MMNode && ExistingNode->GetClass()->GetName().Contains(TEXT("Root")))
        {
            ResultNode = ExistingNode;
            break;
        }
        if (ExistingNode != MMNode && ExistingNode->GetClass()->GetName().Contains(TEXT("StateResult")))
        {
            ResultNode = ExistingNode;
            break;
        }
    }

    if (ResultNode)
    {
        // Find output pin on MMNode and input pin on ResultNode
        UEdGraphPin* OutputPin = nullptr;
        for (UEdGraphPin* Pin : MMNode->Pins)
        {
            if (Pin->Direction == EGPD_Output)
            {
                OutputPin = Pin;
                break;
            }
        }

        UEdGraphPin* InputPin = nullptr;
        for (UEdGraphPin* Pin : ResultNode->Pins)
        {
            if (Pin->Direction == EGPD_Input)
            {
                InputPin = Pin;
                break;
            }
        }

        if (OutputPin && InputPin)
        {
            OutputPin->MakeLinkTo(InputPin);
        }
    }

    AnimBP->MarkPackageDirty();
    return UCLI_OK(MMNode->NodeGuid.ToString());
}
