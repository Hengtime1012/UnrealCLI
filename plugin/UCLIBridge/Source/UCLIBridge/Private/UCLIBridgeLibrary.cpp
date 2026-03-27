#include "UCLIBridgeLibrary.h"
#include "UCLITransaction.h"
#include "Editor.h"
#include "FileHelpers.h"
#include "HAL/PlatformMisc.h"
#include "UObject/UObjectIterator.h"
#include "UObject/UnrealType.h"
#include "Serialization/JsonWriter.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIResponse.h"

FString UUCLIBridgeLibrary::GetVersion()
{
    return UCLI_OK(TEXT("1.0.0"));
}

bool UUCLIBridgeLibrary::IsPluginLoaded()
{
    return UCLI_BOOL_OK();
}

static FString PropertyTypeToString(FProperty* Prop)
{
    if (!Prop) return TEXT("unknown");
    if (Prop->IsA<FBoolProperty>()) return TEXT("bool");
    if (Prop->IsA<FIntProperty>()) return TEXT("int32");
    if (Prop->IsA<FInt64Property>()) return TEXT("int64");
    if (Prop->IsA<FFloatProperty>()) return TEXT("float");
    if (Prop->IsA<FDoubleProperty>()) return TEXT("double");
    if (Prop->IsA<FStrProperty>()) return TEXT("FString");
    if (Prop->IsA<FNameProperty>()) return TEXT("FName");
    if (Prop->IsA<FTextProperty>()) return TEXT("FText");
    if (FStructProperty* StructProp = CastField<FStructProperty>(Prop))
        return StructProp->Struct->GetName();
    if (FObjectProperty* ObjProp = CastField<FObjectProperty>(Prop))
        return ObjProp->PropertyClass->GetName();
    if (FEnumProperty* EnumProp = CastField<FEnumProperty>(Prop))
        return EnumProp->GetEnum()->GetName();
    if (Prop->IsA<FByteProperty>())
    {
        FByteProperty* ByteProp = CastField<FByteProperty>(Prop);
        if (ByteProp->Enum) return ByteProp->Enum->GetName();
        return TEXT("uint8");
    }
    if (Prop->IsA<FArrayProperty>()) return TEXT("TArray");
    if (Prop->IsA<FMapProperty>()) return TEXT("TMap");
    if (Prop->IsA<FSetProperty>()) return TEXT("TSet");
    return Prop->GetCPPType();
}

FString UUCLIBridgeLibrary::ListFunctionsOnObject(const FString& ObjectPath)
{
    UObject* Obj = StaticFindObject(UObject::StaticClass(), nullptr, *ObjectPath);
    if (!Obj)
    {
        Obj = LoadObject<UObject>(nullptr, *ObjectPath);
    }
    if (!Obj)
    {
        return UCLI_FAIL("Could not find or load object: %s", *ObjectPath)
            .Hint("Use FindAssets to search for valid asset paths, or use /Script/Engine.<ClassName> for engine classes");
    }

    UClass* Class = Obj->IsA<UClass>() ? Cast<UClass>(Obj) : Obj->GetClass();

    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);

    Writer->WriteArrayStart();

    for (TFieldIterator<UFunction> It(Class); It; ++It)
    {
        UFunction* Func = *It;
        if (!Func->HasAnyFunctionFlags(FUNC_BlueprintCallable)) continue;

        Writer->WriteObjectStart();
        Writer->WriteValue(TEXT("name"), Func->GetName());

        // Return type
        FProperty* ReturnProp = Func->GetReturnProperty();
        Writer->WriteValue(TEXT("returnType"), ReturnProp ? PropertyTypeToString(ReturnProp) : TEXT("void"));

        // Is it static?
        Writer->WriteValue(TEXT("isStatic"), Func->HasAnyFunctionFlags(FUNC_Static));

        // Parameters
        Writer->WriteArrayStart(TEXT("params"));
        for (TFieldIterator<FProperty> ParamIt(Func); ParamIt; ++ParamIt)
        {
            FProperty* Param = *ParamIt;
            if (Param->HasAnyPropertyFlags(CPF_ReturnParm)) continue;

            Writer->WriteObjectStart();
            Writer->WriteValue(TEXT("name"), Param->GetName());
            Writer->WriteValue(TEXT("type"), PropertyTypeToString(Param));
            Writer->WriteValue(TEXT("isOut"), Param->HasAnyPropertyFlags(CPF_OutParm) && !Param->HasAnyPropertyFlags(CPF_ReferenceParm));
            Writer->WriteObjectEnd();
        }
        Writer->WriteArrayEnd();

        Writer->WriteObjectEnd();
    }

    Writer->WriteArrayEnd();
    Writer->Close();

    return UCLI_OK(Output);
}

FString UUCLIBridgeLibrary::DescribeObject(const FString& ObjectPath)
{
    UObject* Obj = StaticFindObject(UObject::StaticClass(), nullptr, *ObjectPath);
    if (!Obj)
    {
        Obj = LoadObject<UObject>(nullptr, *ObjectPath);
    }
    if (!Obj)
    {
        return UCLI_FAIL("Could not find or load object: %s", *ObjectPath)
            .Hint("Use DescribeObject to discover properties on any UObject class");
    }

    UClass* Class = Obj->IsA<UClass>() ? Cast<UClass>(Obj) : Obj->GetClass();

    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);

    Writer->WriteObjectStart();
    Writer->WriteValue(TEXT("class"), Class->GetName());
    Writer->WriteValue(TEXT("path"), Obj->GetPathName());

    // Properties
    Writer->WriteArrayStart(TEXT("properties"));
    for (TFieldIterator<FProperty> It(Class); It; ++It)
    {
        FProperty* Prop = *It;
        if (!Prop->HasAnyPropertyFlags(CPF_Edit | CPF_BlueprintVisible)) continue;

        Writer->WriteObjectStart();
        Writer->WriteValue(TEXT("name"), Prop->GetName());
        Writer->WriteValue(TEXT("type"), PropertyTypeToString(Prop));
        Writer->WriteValue(TEXT("editable"), Prop->HasAnyPropertyFlags(CPF_Edit));
        Writer->WriteValue(TEXT("blueprintVisible"), Prop->HasAnyPropertyFlags(CPF_BlueprintVisible));
        Writer->WriteObjectEnd();
    }
    Writer->WriteArrayEnd();

    // Function count
    int32 FuncCount = 0;
    for (TFieldIterator<UFunction> It(Class); It; ++It)
    {
        if (It->HasAnyFunctionFlags(FUNC_BlueprintCallable)) FuncCount++;
    }
    Writer->WriteValue(TEXT("callableFunctionCount"), FuncCount);

    Writer->WriteObjectEnd();
    Writer->Close();

    return UCLI_OK(Output);
}

FString UUCLIBridgeLibrary::AuditEditorCapabilities()
{
    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);

    Writer->WriteObjectStart();

    // ── 1. All UFactory subclasses = asset types that need multi-step creation ──
    Writer->WriteArrayStart(TEXT("factories"));
    for (TObjectIterator<UClass> It; It; ++It)
    {
        if (It->IsChildOf(UFactory::StaticClass()) && !It->HasAnyClassFlags(CLASS_Abstract) && *It != UFactory::StaticClass())
        {
            UFactory* CDO = It->GetDefaultObject<UFactory>();
            if (!CDO) continue;
            UClass* Supported = CDO->GetSupportedClass();
            if (!Supported) continue;

            Writer->WriteObjectStart();
            Writer->WriteValue(TEXT("factory"), It->GetName());
            Writer->WriteValue(TEXT("createsClass"), Supported->GetName());
            Writer->WriteValue(TEXT("description"), CDO->GetDefaultNewAssetName());

            // Check if we already have a bridge function for this
            bool bHasBridge = false;
            FString ClassName = Supported->GetName();
            // Known bridged types
            static TArray<FString> BridgedTypes = {
                TEXT("Blueprint"), TEXT("Material"), TEXT("MaterialInstanceConstant"),
                TEXT("MaterialFunction"), TEXT("LevelSequence"), TEXT("AnimMontage"),
                TEXT("AnimComposite"), TEXT("BlendSpace"), TEXT("BlendSpace1D"),
                TEXT("AnimBlueprint"), TEXT("PoseAsset"), TEXT("PoseSearchSchema"),
                TEXT("NiagaraSystem"), TEXT("WidgetBlueprint"), TEXT("World")
            };
            for (const FString& BT : BridgedTypes)
            {
                if (ClassName.Contains(BT)) { bHasBridge = true; break; }
            }
            Writer->WriteValue(TEXT("hasBridge"), bHasBridge);
            Writer->WriteObjectEnd();
        }
    }
    Writer->WriteArrayEnd();

    // ── 2. Editor subsystems — these have UFUNCTIONs callable via Remote Control ──
    Writer->WriteArrayStart(TEXT("editorSubsystems"));
    for (TObjectIterator<UClass> It; It; ++It)
    {
        if (It->IsChildOf(UEditorSubsystem::StaticClass()) && !It->HasAnyClassFlags(CLASS_Abstract))
        {
            int32 FuncCount = 0;
            TArray<FString> FuncNames;
            for (TFieldIterator<UFunction> FIt(*It, EFieldIteratorFlags::ExcludeSuper); FIt; ++FIt)
            {
                if (FIt->HasAnyFunctionFlags(FUNC_BlueprintCallable))
                {
                    FuncCount++;
                    if (FuncNames.Num() < 10) FuncNames.Add(FIt->GetName());
                }
            }

            if (FuncCount > 0)
            {
                Writer->WriteObjectStart();
                Writer->WriteValue(TEXT("class"), It->GetName());
                Writer->WriteValue(TEXT("callableFunctions"), FuncCount);
                Writer->WriteArrayStart(TEXT("sampleFunctions"));
                for (const FString& Name : FuncNames)
                {
                    Writer->WriteValue(Name);
                }
                Writer->WriteArrayEnd();
                Writer->WriteObjectEnd();
            }
        }
    }
    Writer->WriteArrayEnd();

    // ── 3. Blueprint function libraries — already callable, but which ones exist? ──
    Writer->WriteArrayStart(TEXT("functionLibraries"));
    for (TObjectIterator<UClass> It; It; ++It)
    {
        if (It->IsChildOf(UBlueprintFunctionLibrary::StaticClass()) && !It->HasAnyClassFlags(CLASS_Abstract))
        {
            int32 FuncCount = 0;
            for (TFieldIterator<UFunction> FIt(*It, EFieldIteratorFlags::ExcludeSuper); FIt; ++FIt)
            {
                if (FIt->HasAnyFunctionFlags(FUNC_BlueprintCallable)) FuncCount++;
            }

            if (FuncCount > 3) // Only list libraries with meaningful function counts
            {
                Writer->WriteObjectStart();
                Writer->WriteValue(TEXT("class"), It->GetName());
                Writer->WriteValue(TEXT("module"), It->GetOuterUPackage()->GetName());
                Writer->WriteValue(TEXT("callableFunctions"), FuncCount);

                // Is this one of ours?
                bool bIsUCLI = It->GetName().StartsWith(TEXT("UCLI"));
                Writer->WriteValue(TEXT("isUCLIBridge"), bIsUCLI);
                Writer->WriteObjectEnd();
            }
        }
    }
    Writer->WriteArrayEnd();

    // ── 4. Summary stats ──
    int32 totalFactories = 0, unbridgedFactories = 0;
    for (TObjectIterator<UClass> It; It; ++It)
    {
        if (It->IsChildOf(UFactory::StaticClass()) && !It->HasAnyClassFlags(CLASS_Abstract) && *It != UFactory::StaticClass())
        {
            UFactory* CDO = It->GetDefaultObject<UFactory>();
            if (CDO && CDO->GetSupportedClass())
            {
                totalFactories++;
                // Check if bridged
                bool bHasBridge = false;
                FString ClassName = CDO->GetSupportedClass()->GetName();
                static TArray<FString> BridgedTypes2 = {
                    TEXT("Blueprint"), TEXT("Material"), TEXT("MaterialInstanceConstant"),
                    TEXT("MaterialFunction"), TEXT("LevelSequence"), TEXT("AnimMontage"),
                    TEXT("AnimComposite"), TEXT("BlendSpace"), TEXT("BlendSpace1D"),
                    TEXT("AnimBlueprint"), TEXT("PoseAsset"), TEXT("PoseSearchSchema"),
                    TEXT("NiagaraSystem"), TEXT("WidgetBlueprint"), TEXT("World")
                };
                for (const FString& BT : BridgedTypes2)
                {
                    if (ClassName.Contains(BT)) { bHasBridge = true; break; }
                }
                if (!bHasBridge) unbridgedFactories++;
            }
        }
    }

    Writer->WriteObjectStart(TEXT("summary"));
    Writer->WriteValue(TEXT("totalFactories"), totalFactories);
    Writer->WriteValue(TEXT("bridgedFactories"), totalFactories - unbridgedFactories);
    Writer->WriteValue(TEXT("unbridgedFactories"), unbridgedFactories);
    Writer->WriteValue(TEXT("message"), FString::Printf(TEXT("%d asset types need factory-based creation. %d already have bridge functions. %d remaining."), totalFactories, totalFactories - unbridgedFactories, unbridgedFactories));
    Writer->WriteObjectEnd();

    Writer->WriteObjectEnd();
    Writer->Close();

    return UCLI_OK(Output);
}

FString UUCLIBridgeLibrary::DumpAllCallableFunctions()
{
    // This iterates EVERY UClass in the engine and dumps every BlueprintCallable UFUNCTION.
    // Groups by class name. Only includes classes that have at least 1 callable function.
    // Output is JSON: { "ClassName": [{ "name", "returnType", "params": [{ "name", "type" }] }], ... }

    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);

    Writer->WriteObjectStart();

    int32 TotalClasses = 0;
    int32 TotalFunctions = 0;

    for (TObjectIterator<UClass> ClassIt; ClassIt; ++ClassIt)
    {
        UClass* Class = *ClassIt;
        if (Class->HasAnyClassFlags(CLASS_Abstract | CLASS_NewerVersionExists)) continue;

        // Collect callable functions (exclude super to avoid duplicates)
        TArray<UFunction*> CallableFuncs;
        for (TFieldIterator<UFunction> FuncIt(Class, EFieldIteratorFlags::ExcludeSuper); FuncIt; ++FuncIt)
        {
            if (FuncIt->HasAnyFunctionFlags(FUNC_BlueprintCallable))
            {
                CallableFuncs.Add(*FuncIt);
            }
        }

        if (CallableFuncs.Num() == 0) continue;

        TotalClasses++;
        TotalFunctions += CallableFuncs.Num();

        Writer->WriteArrayStart(Class->GetName());

        for (UFunction* Func : CallableFuncs)
        {
            Writer->WriteObjectStart();
            Writer->WriteValue(TEXT("name"), Func->GetName());
            Writer->WriteValue(TEXT("isStatic"), Func->HasAnyFunctionFlags(FUNC_Static));

            // Return type
            FProperty* ReturnProp = Func->GetReturnProperty();
            Writer->WriteValue(TEXT("returnType"), ReturnProp ? PropertyTypeToString(ReturnProp) : TEXT("void"));

            // Params
            Writer->WriteArrayStart(TEXT("params"));
            for (TFieldIterator<FProperty> ParamIt(Func); ParamIt; ++ParamIt)
            {
                if (ParamIt->HasAnyPropertyFlags(CPF_ReturnParm)) continue;
                Writer->WriteObjectStart();
                Writer->WriteValue(TEXT("name"), ParamIt->GetName());
                Writer->WriteValue(TEXT("type"), PropertyTypeToString(*ParamIt));
                Writer->WriteObjectEnd();
            }
            Writer->WriteArrayEnd();

            Writer->WriteObjectEnd();
        }

        Writer->WriteArrayEnd();
    }

    Writer->WriteObjectEnd();
    Writer->Close();

    // Prepend stats as a comment (Remote Control returns just the ReturnValue string)
    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: DumpAllCallableFunctions — %d classes, %d functions"), TotalClasses, TotalFunctions);

    return UCLI_OK(Output);
}

// ── Helper: map UCLI class name → domain name ──
static FString ClassNameToDomain(const FString& ClassName)
{
    // Strip "UUCLI" prefix and "Library" suffix to get domain
    // e.g. "UUCLIBlueprintLibrary" → "blueprint"
    static TMap<FString, FString> Map = {
        { TEXT("UUCLIBridgeLibrary"),         TEXT("health") },
        { TEXT("UUCLIBlueprintLibrary"),       TEXT("blueprint") },
        { TEXT("UUCLIMaterialLibrary"),        TEXT("material") },
        { TEXT("UUCLISequencerLibrary"),       TEXT("sequencer") },
        { TEXT("UUCLIAnimationLibrary"),       TEXT("animation") },
        { TEXT("UUCLINiagaraLibrary"),         TEXT("niagara") },
        { TEXT("UUCLIWidgetLibrary"),          TEXT("umg") },
        { TEXT("UUCLILevelLibrary"),           TEXT("level") },
        { TEXT("UUCLIAssetLibrary"),           TEXT("asset") },
        { TEXT("UUCLIPhysicsLibrary"),         TEXT("physics") },
        { TEXT("UUCLIAILibrary"),              TEXT("ai") },
        { TEXT("UUCLIDataLibrary"),            TEXT("data") },
        { TEXT("UUCLILandscapeLibrary"),       TEXT("landscape") },
        { TEXT("UUCLIControlRigLibrary"),      TEXT("controlrig") },
        { TEXT("UUCLIAudioLibrary"),           TEXT("audio") },
        { TEXT("UUCLIPCGLibrary"),             TEXT("pcg") },
        { TEXT("UUCLISkeletalMeshLibrary"),    TEXT("skeletalmesh") },
        { TEXT("UUCLIStaticMeshLibrary"),      TEXT("staticmesh") },
        { TEXT("UUCLIRenderLibrary"),          TEXT("render") },
        { TEXT("UUCLISourceControlLibrary"),   TEXT("sourcecontrol") },
        { TEXT("UUCLIFoliageLibrary"),         TEXT("foliage") },
        { TEXT("UUCLIChaosLibrary"),           TEXT("chaos") },
        { TEXT("UUCLIWaterLibrary"),           TEXT("water") },
        { TEXT("UUCLIChooserTableLibrary"),    TEXT("chooser") },
    };

    const FString* Found = Map.Find(ClassName);
    return Found ? *Found : TEXT("unknown");
}

// ── Helper: collect all UCLI bridge functions into a flat array ──
struct FBridgeFunction
{
    FString Domain;
    FString Library;
    FString FunctionName;
    UFunction* Function;
};

static TArray<FBridgeFunction> CollectAllBridgeFunctions()
{
    TArray<FBridgeFunction> All;

    for (TObjectIterator<UClass> ClassIt; ClassIt; ++ClassIt)
    {
        UClass* Class = *ClassIt;
        if (!Class->IsChildOf(UBlueprintFunctionLibrary::StaticClass())) continue;
        FString ClassName = Class->GetName();
        if (!ClassName.StartsWith(TEXT("UCLI"))) continue;

        FString Domain = ClassNameToDomain(ClassName);
        FString LibName = ClassName;

        for (TFieldIterator<UFunction> FuncIt(Class, EFieldIteratorFlags::ExcludeSuper); FuncIt; ++FuncIt)
        {
            UFunction* Func = *FuncIt;
            if (!Func->HasAnyFunctionFlags(FUNC_Static | FUNC_BlueprintCallable)) continue;
            if (!Func->HasMetaData(TEXT("Category"))) continue;
            FString Category = Func->GetMetaData(TEXT("Category"));
            if (!Category.Contains(TEXT("UCLIBridge"))) continue;

            FBridgeFunction Entry;
            Entry.Domain = Domain;
            Entry.Library = LibName;
            Entry.FunctionName = Func->GetName();
            Entry.Function = Func;
            All.Add(Entry);
        }
    }

    return All;
}

FString UUCLIBridgeLibrary::ListAllCommands()
{
    TArray<FBridgeFunction> All = CollectAllBridgeFunctions();

    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);

    Writer->WriteArrayStart();

    for (const FBridgeFunction& Entry : All)
    {
        Writer->WriteObjectStart();
        Writer->WriteValue(TEXT("domain"), Entry.Domain);
        Writer->WriteValue(TEXT("functionName"), Entry.FunctionName);
        Writer->WriteValue(TEXT("library"), Entry.Library);

        // Return type
        FProperty* ReturnProp = Entry.Function->GetReturnProperty();
        Writer->WriteValue(TEXT("returnType"), ReturnProp ? PropertyTypeToString(ReturnProp) : TEXT("void"));

        // Parameters
        Writer->WriteArrayStart(TEXT("params"));
        for (TFieldIterator<FProperty> ParamIt(Entry.Function); ParamIt; ++ParamIt)
        {
            FProperty* Param = *ParamIt;
            if (Param->HasAnyPropertyFlags(CPF_ReturnParm)) continue;
            if (Param->HasAnyPropertyFlags(CPF_OutParm) && !Param->HasAnyPropertyFlags(CPF_ReferenceParm)) continue;

            Writer->WriteObjectStart();
            Writer->WriteValue(TEXT("name"), Param->GetName());
            Writer->WriteValue(TEXT("type"), PropertyTypeToString(Param));
            Writer->WriteObjectEnd();
        }
        Writer->WriteArrayEnd();

        Writer->WriteObjectEnd();
    }

    Writer->WriteArrayEnd();
    Writer->Close();

    UE_LOG(LogTemp, Log, TEXT("UCLIBridge: ListAllCommands — %d commands"), All.Num());
    return UCLI_OK(Output);
}

FString UUCLIBridgeLibrary::CanExecute(const FString& FunctionName)
{
    TArray<FBridgeFunction> All = CollectAllBridgeFunctions();

    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);

    Writer->WriteObjectStart();
    Writer->WriteValue(TEXT("functionName"), FunctionName);

    // Exact match check
    for (const FBridgeFunction& Entry : All)
    {
        if (Entry.FunctionName.Equals(FunctionName, ESearchCase::IgnoreCase))
        {
            Writer->WriteValue(TEXT("available"), true);
            Writer->WriteValue(TEXT("domain"), Entry.Domain);
            Writer->WriteValue(TEXT("library"), Entry.Library);
            Writer->WriteValue(TEXT("suggestion"), TEXT(""));
            Writer->WriteObjectEnd();
            Writer->Close();
            return UCLI_OK(Output);
        }
    }

    // Not found — find similar names via substring and Levenshtein-style matching
    Writer->WriteValue(TEXT("available"), false);

    FString SearchLower = FunctionName.ToLower();
    TArray<TPair<int32, FString>> Scored; // score, "FuncName (domain)"

    for (const FBridgeFunction& Entry : All)
    {
        FString EntryLower = Entry.FunctionName.ToLower();
        int32 Score = 0;

        // Exact substring match (strong signal)
        if (EntryLower.Contains(SearchLower) || SearchLower.Contains(EntryLower))
        {
            Score += 100;
        }

        // Word overlap: split by uppercase boundaries and check overlap
        // e.g. "CreateBlueprint" vs "CreateBlueprintAsset" share "Create" and "Blueprint"
        TArray<FString> SearchWords;
        TArray<FString> EntryWords;

        // Split on uppercase boundaries
        auto SplitPascal = [](const FString& Str) -> TArray<FString>
        {
            TArray<FString> Words;
            FString Current;
            for (int32 i = 0; i < Str.Len(); ++i)
            {
                if (FChar::IsUpper(Str[i]) && Current.Len() > 0)
                {
                    Words.Add(Current.ToLower());
                    Current.Empty();
                }
                Current += Str[i];
            }
            if (Current.Len() > 0) Words.Add(Current.ToLower());
            return Words;
        };

        SearchWords = SplitPascal(FunctionName);
        EntryWords = SplitPascal(Entry.FunctionName);

        for (const FString& SW : SearchWords)
        {
            for (const FString& EW : EntryWords)
            {
                if (SW == EW) Score += 30;
                else if (EW.Contains(SW) || SW.Contains(EW)) Score += 15;
            }
        }

        if (Score > 0)
        {
            Scored.Add(TPair<int32, FString>(Score, FString::Printf(TEXT("%s (%s)"), *Entry.FunctionName, *Entry.Domain)));
        }
    }

    // Sort descending by score
    Scored.Sort([](const TPair<int32, FString>& A, const TPair<int32, FString>& B)
    {
        return A.Key > B.Key;
    });

    // Build suggestion string from top matches (up to 5)
    if (Scored.Num() > 0)
    {
        FString Suggestion = TEXT("Did you mean: ");
        int32 Count = FMath::Min(Scored.Num(), 5);
        for (int32 i = 0; i < Count; ++i)
        {
            if (i > 0) Suggestion += TEXT(", ");
            Suggestion += Scored[i].Value;
        }
        Writer->WriteValue(TEXT("suggestion"), Suggestion);

        // Also emit as array for programmatic use
        Writer->WriteArrayStart(TEXT("alternatives"));
        for (int32 i = 0; i < Count; ++i)
        {
            Writer->WriteValue(Scored[i].Value);
        }
        Writer->WriteArrayEnd();
    }
    else
    {
        Writer->WriteValue(TEXT("suggestion"), TEXT("No similar bridge functions found. Use ListAllCommands() to see everything available, or try a direct engine call via ListFunctionsOnObject()."));
    }

    Writer->WriteObjectEnd();
    Writer->Close();
    return UCLI_OK(Output);
}

FString UUCLIBridgeLibrary::BeginTransaction(const FString& Description)
{
    if (!GEditor)
    {
        return UCLI_FAIL("GEditor not available")
            .Hint("Transactions require the editor to be running");
    }

    GEditor->BeginTransaction(FText::FromString(Description));
    return UCLI_OK(FString::Printf(TEXT("Transaction started: %s"), *Description));
}

bool UUCLIBridgeLibrary::EndTransaction(bool bCancel)
{
    if (!GEditor)
    {
        return UCLI_BOOL_FAIL("GEditor not available")
            .Hint("Transactions require the editor to be running");
    }

    if (bCancel)
    {
        GEditor->CancelTransaction(0);
    }
    GEditor->EndTransaction();
    return UCLI_BOOL_OK();
}

bool UUCLIBridgeLibrary::SuppressDialogs(bool bSuppress)
{
    GIsRunningUnattendedScript = bSuppress;
    return UCLI_BOOL_OK();
}

bool UUCLIBridgeLibrary::RequestEditorClose()
{
    if (!GEditor) return UCLI_BOOL_FAIL("No editor instance").Hint("Editor must be running");

    // Clear all dirty flags to avoid save prompts
    TArray<UPackage*> DirtyPackages;
    FEditorFileUtils::GetDirtyWorldPackages(DirtyPackages);
    FEditorFileUtils::GetDirtyContentPackages(DirtyPackages);
    for (UPackage* Pkg : DirtyPackages)
    {
        Pkg->SetDirtyFlag(false);
    }

    // Stop PIE if running
    if (GEditor->PlayWorld)
    {
        GEditor->RequestEndPlayMap();
    }

    // Request clean shutdown
    FPlatformMisc::RequestExit(false);
    return UCLI_BOOL_OK();
}
