#include "ControlRig/UCLIControlRigLibrary.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "Kismet2/KismetEditorUtilities.h"
#include "UCLIResponse.h"

// ControlRig functions require ControlRigDeveloper/ControlRigEditor modules
// which cause dyld crashes when linked statically. Using IAssetTools factory pattern only.

FString UUCLIControlRigLibrary::CreateControlRig(const FString& SkeletonPath, const FString& PackagePath, const FString& Name)
{
    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();
    TArray<UFactory*> Factories = AssetTools.GetNewAssetFactories();
    UFactory* RigFactory = nullptr;
    for (UFactory* F : Factories)
    {
        if (F && F->GetSupportedClass() && F->GetSupportedClass()->GetName().Contains(TEXT("ControlRigBlueprint")))
        {
            RigFactory = F;
            break;
        }
    }
    if (!RigFactory)
    {
        return UCLI_FAIL("Could not find ControlRig factory")
            .Hint("Ensure the ControlRig plugin is enabled in the project");
    }
    UObject* Asset = AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), nullptr, RigFactory);
    if (!Asset)
    {
        return UCLI_FAIL("Failed to create ControlRig %s at %s", *Name, *PackagePath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }
    return UCLI_OK(Asset->GetPathName());
}

FString UUCLIControlRigLibrary::AddControl(const FString& ControlRigPath, const FString& ControlName, const FString& ControlType, const FString& BoneName)
{
    return UCLI_FAIL("AddControl requires ControlRigDeveloper module")
        .Hint("Use the ControlRig editor directly, or use FindAssets with ClassFilter=ControlRigBlueprint to verify the asset exists");
}

bool UUCLIControlRigLibrary::AddBone(const FString& ControlRigPath, const FString& BoneName, const FString& ParentBoneName)
{
    return UCLI_BOOL_FAIL("AddBone requires ControlRigDeveloper module")
        .Hint("Use the ControlRig editor directly, or use FindAssets with ClassFilter=ControlRigBlueprint to verify the asset exists");
}

bool UUCLIControlRigLibrary::SetControlValue(const FString& ControlRigPath, const FString& ControlName, const FString& ValueJson)
{
    return UCLI_BOOL_FAIL("SetControlValue requires ControlRigDeveloper module")
        .Hint("Use the ControlRig editor directly, or use FindAssets with ClassFilter=ControlRigBlueprint to verify the asset exists");
}

FString UUCLIControlRigLibrary::ListControls(const FString& ControlRigPath)
{
    return UCLI_FAIL("ListControls requires ControlRigDeveloper module")
        .Hint("Use FindAssets with ClassFilter=ControlRigBlueprint to find ControlRig assets");
}

FString UUCLIControlRigLibrary::ListBones(const FString& ControlRigPath)
{
    return UCLI_FAIL("ListBones requires ControlRigDeveloper module")
        .Hint("Use FindAssets with ClassFilter=ControlRigBlueprint to find ControlRig assets");
}

bool UUCLIControlRigLibrary::CompileControlRig(const FString& ControlRigPath)
{
    UBlueprint* BP = LoadObject<UBlueprint>(nullptr, *ControlRigPath);
    if (!BP)
    {
        return UCLI_BOOL_FAIL("Could not load ControlRig %s", *ControlRigPath)
            .Hint("Use FindAssets with ClassFilter=ControlRigBlueprint to find valid ControlRig paths");
    }
    FKismetEditorUtilities::CompileBlueprint(BP);
    return UCLI_BOOL_OK();
}

bool UUCLIControlRigLibrary::SetControlParent(const FString& ControlRigPath, const FString& ControlName, const FString& ParentName)
{
    return UCLI_BOOL_FAIL("SetControlParent requires ControlRigDeveloper module")
        .Hint("Use the ControlRig editor directly, or use FindAssets with ClassFilter=ControlRigBlueprint to verify the asset exists");
}
