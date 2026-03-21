#include "UCLIRegistryGenerator.h"

#include "Blueprint/UCLIBlueprintLibrary.h"
#include "Material/UCLIMaterialLibrary.h"
#include "Sequencer/UCLISequencerLibrary.h"
#include "Animation/UCLIAnimationLibrary.h"
#include "Niagara/UCLINiagaraLibrary.h"
#include "UMG/UCLIWidgetLibrary.h"
#include "Level/UCLILevelLibrary.h"
#include "Asset/UCLIAssetLibrary.h"
#include "Physics/UCLIPhysicsLibrary.h"
#include "AI/UCLIAILibrary.h"
#include "Data/UCLIDataLibrary.h"
#include "Landscape/UCLILandscapeLibrary.h"
#include "ControlRig/UCLIControlRigLibrary.h"
#include "Audio/UCLIAudioLibrary.h"
#include "PCG/UCLIPCGLibrary.h"
#include "SkeletalMesh/UCLISkeletalMeshLibrary.h"
#include "StaticMesh/UCLIStaticMeshLibrary.h"
#include "Render/UCLIRenderLibrary.h"
#include "SourceControl/UCLISourceControlLibrary.h"
#include "Foliage/UCLIFoliageLibrary.h"
#include "Chaos/UCLIChaosLibrary.h"
#include "Water/UCLIWaterLibrary.h"
#include "ChooserTable/UCLIChooserTableLibrary.h"
#include "UCLIBridgeLibrary.h"

#include "Serialization/JsonWriter.h"
#include "Policies/CondensedJsonPrintPolicy.h"
#include "UObject/UnrealType.h"

static FString ParamTypeToString(FProperty* Prop)
{
    if (Prop->IsA<FBoolProperty>()) return TEXT("bool");
    if (Prop->IsA<FIntProperty>()) return TEXT("int");
    if (Prop->IsA<FFloatProperty>() || Prop->IsA<FDoubleProperty>()) return TEXT("float");
    if (Prop->IsA<FStrProperty>() || Prop->IsA<FNameProperty>() || Prop->IsA<FTextProperty>()) return TEXT("string");
    return TEXT("string"); // fallback
}

static FString PascalToCamel(const FString& Pascal)
{
    if (Pascal.IsEmpty()) return Pascal;
    FString Result = Pascal;
    Result[0] = FChar::ToLower(Result[0]);
    // Handle common prefixes: bSomething → something (strip the b for bools)
    if (Result.Len() > 1 && Result[0] == 'b' && FChar::IsUpper(Result[1]))
    {
        Result = Result.Mid(1);
        Result[0] = FChar::ToLower(Result[0]);
    }
    return Result;
}

static FString FunctionNameToAction(const FString& FuncName)
{
    // Convert PascalCase to snake_case: AddAnimNotify → add_anim_notify
    FString Result;
    for (int32 i = 0; i < FuncName.Len(); ++i)
    {
        TCHAR Ch = FuncName[i];
        if (FChar::IsUpper(Ch) && i > 0)
        {
            // Don't add underscore between consecutive capitals (e.g. "BP" → "bp")
            bool bPrevUpper = FChar::IsUpper(FuncName[i - 1]);
            bool bNextLower = (i + 1 < FuncName.Len()) && FChar::IsLower(FuncName[i + 1]);
            if (!bPrevUpper || bNextLower)
            {
                Result += TEXT("_");
            }
        }
        Result += FChar::ToLower(Ch);
    }
    return Result;
}

static void EmitClassFunctions(
    UClass* Class,
    const FString& Domain,
    const FString& LibraryClassName,
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>>& Writer)
{
    for (TFieldIterator<UFunction> It(Class, EFieldIteratorFlags::ExcludeSuper); It; ++It)
    {
        UFunction* Func = *It;
        if (!Func->HasAnyFunctionFlags(FUNC_Static | FUNC_BlueprintCallable)) continue;
        if (!Func->HasMetaData(TEXT("Category"))) continue;
        FString Category = Func->GetMetaData(TEXT("Category"));
        if (!Category.Contains(TEXT("UCLIBridge"))) continue;

        FString FuncName = Func->GetName();
        FString ActionName = FunctionNameToAction(FuncName);
        FString Key = Domain + TEXT(".") + ActionName;

        // Determine return type
        FString ReturnType = TEXT("void");
        FProperty* ReturnProp = Func->GetReturnProperty();
        if (ReturnProp)
        {
            if (ReturnProp->IsA<FBoolProperty>())
            {
                ReturnType = TEXT("bool");
            }
            else if (ReturnProp->IsA<FStrProperty>())
            {
                // Heuristic: function names starting with Create/Add that return FString → assetPath
                // Functions with List/Find → queryResults
                // Functions with Compile → compilationResult
                // Otherwise → message
                if (FuncName.StartsWith(TEXT("Create")) || FuncName.StartsWith(TEXT("Duplicate")) || FuncName.StartsWith(TEXT("Import")))
                    ReturnType = TEXT("assetPath");
                else if (FuncName.StartsWith(TEXT("List")) || FuncName.StartsWith(TEXT("Find")))
                    ReturnType = TEXT("queryResults");
                else if (FuncName.StartsWith(TEXT("Compile")))
                    ReturnType = TEXT("compilationResult");
                else if (FuncName.StartsWith(TEXT("Add")) && (FuncName.Contains(TEXT("Node")) || FuncName.Contains(TEXT("Event")) || FuncName.Contains(TEXT("Variable")) || FuncName.Contains(TEXT("Timeline")) || FuncName.Contains(TEXT("Macro")) || FuncName.Contains(TEXT("Function")) || FuncName.Contains(TEXT("Collapse")) || FuncName.Contains(TEXT("Widget")) || FuncName.Contains(TEXT("Emitter")) || FuncName.Contains(TEXT("Component")) || FuncName.Contains(TEXT("Animation"))))
                    ReturnType = TEXT("nodeId");
                else if (FuncName.Contains(TEXT("Track")) || FuncName.Contains(TEXT("Section")) || FuncName.Contains(TEXT("Binding")))
                    ReturnType = TEXT("trackId");
                else if (FuncName.Contains(TEXT("State")))
                    ReturnType = TEXT("stateId");
                else if (FuncName.Contains(TEXT("Expression")) || FuncName.Contains(TEXT("Parameter")))
                    ReturnType = TEXT("expressionId");
                else if (FuncName.StartsWith(TEXT("Get")))
                    ReturnType = TEXT("message");
                else
                    ReturnType = TEXT("message");
            }
        }

        Writer->WriteObjectStart(Key);
        Writer->WriteValue(TEXT("library"), LibraryClassName);
        Writer->WriteValue(TEXT("functionName"), FuncName);
        Writer->WriteValue(TEXT("returns"), ReturnType);

        Writer->WriteObjectStart(TEXT("params"));

        for (TFieldIterator<FProperty> ParamIt(Func); ParamIt; ++ParamIt)
        {
            FProperty* Param = *ParamIt;
            if (Param->HasAnyPropertyFlags(CPF_ReturnParm)) continue;
            if (Param->HasAnyPropertyFlags(CPF_OutParm) && !Param->HasAnyPropertyFlags(CPF_ReferenceParm)) continue;

            FString ParamName = Param->GetName();
            FString LocalName = PascalToCamel(ParamName);
            FString ParamType = ParamTypeToString(Param);

            Writer->WriteObjectStart(LocalName);
            Writer->WriteValue(TEXT("remoteName"), ParamName);
            Writer->WriteValue(TEXT("type"), ParamType);
            Writer->WriteObjectEnd();
        }

        Writer->WriteObjectEnd(); // params
        Writer->WriteObjectEnd(); // command entry
    }
}

FString UUCLIRegistryGenerator::GenerateRegistry()
{
    FString OutputString;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&OutputString);

    Writer->WriteObjectStart();

    // Emit all library classes with their domain names
    EmitClassFunctions(UUCLIBridgeLibrary::StaticClass(), TEXT("health"), TEXT("UCLIBridgeLibrary"), Writer);
    EmitClassFunctions(UUCLIBlueprintLibrary::StaticClass(), TEXT("blueprint"), TEXT("UCLIBlueprintLibrary"), Writer);
    EmitClassFunctions(UUCLIMaterialLibrary::StaticClass(), TEXT("material"), TEXT("UCLIMaterialLibrary"), Writer);
    EmitClassFunctions(UUCLISequencerLibrary::StaticClass(), TEXT("sequencer"), TEXT("UCLISequencerLibrary"), Writer);
    EmitClassFunctions(UUCLIAnimationLibrary::StaticClass(), TEXT("animation"), TEXT("UCLIAnimationLibrary"), Writer);
    EmitClassFunctions(UUCLINiagaraLibrary::StaticClass(), TEXT("niagara"), TEXT("UCLINiagaraLibrary"), Writer);
    EmitClassFunctions(UUCLIWidgetLibrary::StaticClass(), TEXT("umg"), TEXT("UCLIWidgetLibrary"), Writer);
    EmitClassFunctions(UUCLILevelLibrary::StaticClass(), TEXT("level"), TEXT("UCLILevelLibrary"), Writer);
    EmitClassFunctions(UUCLIAssetLibrary::StaticClass(), TEXT("asset"), TEXT("UCLIAssetLibrary"), Writer);
    EmitClassFunctions(UUCLIPhysicsLibrary::StaticClass(), TEXT("physics"), TEXT("UCLIPhysicsLibrary"), Writer);
    EmitClassFunctions(UUCLIAILibrary::StaticClass(), TEXT("ai"), TEXT("UCLIAILibrary"), Writer);
    EmitClassFunctions(UUCLIDataLibrary::StaticClass(), TEXT("data"), TEXT("UCLIDataLibrary"), Writer);
    EmitClassFunctions(UUCLILandscapeLibrary::StaticClass(), TEXT("landscape"), TEXT("UCLILandscapeLibrary"), Writer);
    EmitClassFunctions(UUCLIControlRigLibrary::StaticClass(), TEXT("controlrig"), TEXT("UCLIControlRigLibrary"), Writer);
    EmitClassFunctions(UUCLIAudioLibrary::StaticClass(), TEXT("audio"), TEXT("UCLIAudioLibrary"), Writer);
    EmitClassFunctions(UUCLIPCGLibrary::StaticClass(), TEXT("pcg"), TEXT("UCLIPCGLibrary"), Writer);
    EmitClassFunctions(UUCLISkeletalMeshLibrary::StaticClass(), TEXT("skeletalmesh"), TEXT("UCLISkeletalMeshLibrary"), Writer);
    EmitClassFunctions(UUCLIStaticMeshLibrary::StaticClass(), TEXT("staticmesh"), TEXT("UCLIStaticMeshLibrary"), Writer);
    EmitClassFunctions(UUCLIRenderLibrary::StaticClass(), TEXT("render"), TEXT("UCLIRenderLibrary"), Writer);
    EmitClassFunctions(UUCLISourceControlLibrary::StaticClass(), TEXT("sourcecontrol"), TEXT("UCLISourceControlLibrary"), Writer);
    EmitClassFunctions(UUCLIFoliageLibrary::StaticClass(), TEXT("foliage"), TEXT("UCLIFoliageLibrary"), Writer);
    EmitClassFunctions(UUCLIChaosLibrary::StaticClass(), TEXT("chaos"), TEXT("UCLIChaosLibrary"), Writer);
    EmitClassFunctions(UUCLIWaterLibrary::StaticClass(), TEXT("water"), TEXT("UCLIWaterLibrary"), Writer);
    EmitClassFunctions(UUCLIChooserTableLibrary::StaticClass(), TEXT("chooser"), TEXT("UCLIChooserTableLibrary"), Writer);

    Writer->WriteObjectEnd();
    Writer->Close();

    return OutputString;
}
