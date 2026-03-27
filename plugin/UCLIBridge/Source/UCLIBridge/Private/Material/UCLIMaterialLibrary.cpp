#include "Material/UCLIMaterialLibrary.h"

#include "Materials/Material.h"
#include "Materials/MaterialInstance.h"
#include "Materials/MaterialInstanceConstant.h"
#include "Materials/MaterialExpressionTextureSample.h"
#include "Materials/MaterialExpressionConstant.h"
#include "Materials/MaterialExpressionConstant2Vector.h"
#include "Materials/MaterialExpressionConstant3Vector.h"
#include "Materials/MaterialExpressionConstant4Vector.h"
#include "Materials/MaterialExpressionMultiply.h"
#include "Materials/MaterialExpressionAdd.h"
#include "Materials/MaterialExpressionLinearInterpolate.h"
#include "Materials/MaterialExpressionTextureCoordinate.h"
#include "Materials/MaterialExpressionScalarParameter.h"
#include "Materials/MaterialExpressionVectorParameter.h"
#include "Materials/MaterialExpressionPanner.h"
#include "Materials/MaterialExpressionTime.h"
#include "Materials/MaterialExpressionSubtract.h"
#include "Materials/MaterialExpressionDivide.h"
#include "Materials/MaterialExpressionPower.h"
#include "Materials/MaterialExpressionClamp.h"
#include "Materials/MaterialExpressionOneMinus.h"
#include "Materials/MaterialExpressionFresnel.h"
#include "Materials/MaterialExpressionNormalize.h"
#include "Materials/MaterialExpressionDotProduct.h"
#include "Materials/MaterialExpressionAppendVector.h"
#include "Materials/MaterialExpressionComponentMask.h"
#include "Materials/MaterialExpressionTextureObject.h"
#include "Materials/MaterialExpressionTextureSampleParameter2D.h"
#include "Materials/MaterialExpressionMaterialFunctionCall.h"
#include "Materials/MaterialFunction.h"
#include "Factories/MaterialFactoryNew.h"
#include "Factories/MaterialInstanceConstantFactoryNew.h"
#include "Factories/MaterialFunctionFactoryNew.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "UCLIResponse.h"

UMaterial* UUCLIMaterialLibrary::LoadMaterialAsset(const FString& MaterialPath)
{
    return LoadObject<UMaterial>(nullptr, *MaterialPath);
}

UMaterialExpression* UUCLIMaterialLibrary::FindExpressionByName(UMaterial* Material, const FString& ExpressionName)
{
    if (!Material) return nullptr;

    for (UMaterialExpression* Expr : Material->GetExpressions())
    {
        if (Expr && Expr->GetName() == ExpressionName)
        {
            return Expr;
        }
    }

    // Also try matching by description/parameter name
    for (UMaterialExpression* Expr : Material->GetExpressions())
    {
        if (Expr && Expr->Desc == ExpressionName)
        {
            return Expr;
        }
    }

    return nullptr;
}

FString UUCLIMaterialLibrary::CreateMaterial(const FString& PackagePath, const FString& Name)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath).Hint("Verify the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UMaterialFactoryNew* Factory = NewObject<UMaterialFactoryNew>();
    UMaterial* NewMaterial = Cast<UMaterial>(Factory->FactoryCreateNew(
        UMaterial::StaticClass(),
        Package,
        FName(*Name),
        RF_Public | RF_Standalone,
        nullptr,
        GWarn
    ));

    if (!NewMaterial)
    {
        return UCLI_FAIL("Failed to create material %s", *Name).Hint("Ensure the name does not conflict with an existing asset at the same path");
    }

    FAssetRegistryModule::AssetCreated(NewMaterial);
    NewMaterial->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, NewMaterial, *PackageFileName, SaveArgs);

    return UCLI_OK(NewMaterial->GetPathName());
}

FString UUCLIMaterialLibrary::AddExpression(const FString& MaterialPath, const FString& ExpressionClass, int32 PosX, int32 PosY)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    // Map string class names to UClass pointers
    UClass* ExprClass = nullptr;

    if (ExpressionClass.Equals(TEXT("TextureSample"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionTextureSample::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Constant"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionConstant::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Constant2Vector"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionConstant2Vector::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Constant3Vector"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionConstant3Vector::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Constant4Vector"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionConstant4Vector::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Multiply"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionMultiply::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Add"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionAdd::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Subtract"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionSubtract::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Divide"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionDivide::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Lerp"), ESearchCase::IgnoreCase) || ExpressionClass.Equals(TEXT("LinearInterpolate"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionLinearInterpolate::StaticClass();
    else if (ExpressionClass.Equals(TEXT("TextureCoordinate"), ESearchCase::IgnoreCase) || ExpressionClass.Equals(TEXT("TexCoord"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionTextureCoordinate::StaticClass();
    else if (ExpressionClass.Equals(TEXT("ScalarParameter"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionScalarParameter::StaticClass();
    else if (ExpressionClass.Equals(TEXT("VectorParameter"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionVectorParameter::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Panner"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionPanner::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Time"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionTime::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Power"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionPower::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Clamp"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionClamp::StaticClass();
    else if (ExpressionClass.Equals(TEXT("OneMinus"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionOneMinus::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Fresnel"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionFresnel::StaticClass();
    else if (ExpressionClass.Equals(TEXT("Normalize"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionNormalize::StaticClass();
    else if (ExpressionClass.Equals(TEXT("DotProduct"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionDotProduct::StaticClass();
    else if (ExpressionClass.Equals(TEXT("AppendVector"), ESearchCase::IgnoreCase) || ExpressionClass.Equals(TEXT("Append"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionAppendVector::StaticClass();
    else if (ExpressionClass.Equals(TEXT("ComponentMask"), ESearchCase::IgnoreCase) || ExpressionClass.Equals(TEXT("Mask"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionComponentMask::StaticClass();
    else if (ExpressionClass.Equals(TEXT("TextureObject"), ESearchCase::IgnoreCase))
        ExprClass = UMaterialExpressionTextureObject::StaticClass();
    else
    {
        // Strip "MaterialExpression" or "UMaterialExpression" prefix if caller passed full class name
        FString Stripped = ExpressionClass;
        if (Stripped.StartsWith(TEXT("UMaterialExpression")))
            Stripped = Stripped.Mid(19);
        else if (Stripped.StartsWith(TEXT("MaterialExpression")))
            Stripped = Stripped.Mid(18);

        // Try to find class dynamically
        FString ClassName = TEXT("MaterialExpression") + Stripped;
        ExprClass = FindObject<UClass>(nullptr, *ClassName);
        if (!ExprClass)
        {
            ClassName = TEXT("UMaterialExpression") + Stripped;
            ExprClass = FindObject<UClass>(nullptr, *ClassName);
        }
    }

    if (!ExprClass)
    {
        return UCLI_FAIL("Unknown expression class %s", *ExpressionClass).Hint("Use short names: Multiply, Add, Subtract, Divide, Lerp, Clamp, Power, OneMinus, Fresnel, TextureSample, ScalarParameter, VectorParameter, TextureCoordinate, Normalize, DotProduct, AppendVector, ComponentMask, TextureObject");
    }

    Material->PreEditChange(nullptr);

    UMaterialExpression* NewExpr = NewObject<UMaterialExpression>(Material, ExprClass, NAME_None, RF_Transactional);
    NewExpr->MaterialExpressionEditorX = PosX;
    NewExpr->MaterialExpressionEditorY = PosY;

    Material->GetExpressionCollection().AddExpression(NewExpr);

    Material->PostEditChange();
    Material->MarkPackageDirty();

    return UCLI_OK(NewExpr->GetName());
}

bool UUCLIMaterialLibrary::ConnectExpression(const FString& MaterialPath, const FString& FromExpr, int32 OutputIndex, const FString& ToInput, int32 InputIndex)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_BOOL_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    UMaterialExpression* SourceExpr = FindExpressionByName(Material, FromExpr);
    if (!SourceExpr)
    {
        return UCLI_BOOL_FAIL("Could not find source expression %s in material %s", *FromExpr, *MaterialPath).Hint("Use ListMaterialExpressions to see available expression names in this material");
    }

    Material->PreEditChange(nullptr);

    // Check if ToInput is a material output property
    bool bConnectedToMaterialOutput = false;

    if (ToInput.Equals(TEXT("BaseColor"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->BaseColor.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("Metallic"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->Metallic.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("Specular"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->Specular.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("Roughness"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->Roughness.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("EmissiveColor"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->EmissiveColor.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("Normal"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->Normal.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("Opacity"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->Opacity.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("OpacityMask"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->OpacityMask.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("WorldPositionOffset"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->WorldPositionOffset.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("AmbientOcclusion"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->AmbientOcclusion.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("Refraction"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->Refraction.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }
    else if (ToInput.Equals(TEXT("SubsurfaceColor"), ESearchCase::IgnoreCase))
    {
        Material->GetEditorOnlyData()->SubsurfaceColor.Connect(OutputIndex, SourceExpr);
        bConnectedToMaterialOutput = true;
    }

    if (!bConnectedToMaterialOutput)
    {
        // Connect between two expressions
        UMaterialExpression* TargetExpr = FindExpressionByName(Material, ToInput);
        if (!TargetExpr)
        {
            Material->PostEditChange();
            return UCLI_BOOL_FAIL("Could not find target expression %s in material %s", *ToInput, *MaterialPath).Hint("Use ListMaterialExpressions to see available expression names, or use a material output name: BaseColor, Metallic, Roughness, Normal, EmissiveColor, Opacity, OpacityMask");
        }

        FExpressionInput* Input = TargetExpr->GetInput(InputIndex);
        if (!Input)
        {
            Material->PostEditChange();
            return UCLI_BOOL_FAIL("Invalid input index %d on expression %s", InputIndex, *ToInput).Hint("Most expressions have inputs at index 0 and 1. Use CompileMaterial to check for material errors after connecting expressions");
        }

        Input->Connect(OutputIndex, SourceExpr);
    }

    Material->PostEditChange();
    Material->MarkPackageDirty();

    return UCLI_BOOL_OK();
}

bool UUCLIMaterialLibrary::SetExpressionParam(const FString& MaterialPath, const FString& ExpressionName, const FString& ParamName, const FString& Value)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_BOOL_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    UMaterialExpression* Expr = FindExpressionByName(Material, ExpressionName);
    if (!Expr)
    {
        return UCLI_BOOL_FAIL("Could not find expression %s in material %s", *ExpressionName, *MaterialPath).Hint("Use ListMaterialExpressions to see available expression names in this material");
    }

    Material->PreEditChange(nullptr);

    bool bSuccess = false;

    // Handle Constant expression
    if (UMaterialExpressionConstant* ConstExpr = Cast<UMaterialExpressionConstant>(Expr))
    {
        if (ParamName.Equals(TEXT("R"), ESearchCase::IgnoreCase) || ParamName.Equals(TEXT("Const"), ESearchCase::IgnoreCase) || ParamName.Equals(TEXT("Value"), ESearchCase::IgnoreCase))
        {
            ConstExpr->R = FCString::Atof(*Value);
            bSuccess = true;
        }
    }
    // Handle Constant3Vector expression
    else if (UMaterialExpressionConstant3Vector* Const3Expr = Cast<UMaterialExpressionConstant3Vector>(Expr))
    {
        if (ParamName.Equals(TEXT("R"), ESearchCase::IgnoreCase))
        {
            FLinearColor Color = Const3Expr->Constant;
            Color.R = FCString::Atof(*Value);
            Const3Expr->Constant = Color;
            bSuccess = true;
        }
        else if (ParamName.Equals(TEXT("G"), ESearchCase::IgnoreCase))
        {
            FLinearColor Color = Const3Expr->Constant;
            Color.G = FCString::Atof(*Value);
            Const3Expr->Constant = Color;
            bSuccess = true;
        }
        else if (ParamName.Equals(TEXT("B"), ESearchCase::IgnoreCase))
        {
            FLinearColor Color = Const3Expr->Constant;
            Color.B = FCString::Atof(*Value);
            Const3Expr->Constant = Color;
            bSuccess = true;
        }
        else if (ParamName.Equals(TEXT("A"), ESearchCase::IgnoreCase))
        {
            FLinearColor Color = Const3Expr->Constant;
            Color.A = FCString::Atof(*Value);
            Const3Expr->Constant = Color;
            bSuccess = true;
        }
        else if (ParamName.Equals(TEXT("Color"), ESearchCase::IgnoreCase) || ParamName.Equals(TEXT("Constant"), ESearchCase::IgnoreCase))
        {
            FLinearColor Color;
            Color.InitFromString(Value);
            Const3Expr->Constant = Color;
            bSuccess = true;
        }
    }
    // Handle Constant4Vector expression
    else if (UMaterialExpressionConstant4Vector* Const4Expr = Cast<UMaterialExpressionConstant4Vector>(Expr))
    {
        if (ParamName.Equals(TEXT("Color"), ESearchCase::IgnoreCase) || ParamName.Equals(TEXT("Constant"), ESearchCase::IgnoreCase))
        {
            FLinearColor Color;
            Color.InitFromString(Value);
            Const4Expr->Constant = Color;
            bSuccess = true;
        }
    }
    // Handle Constant2Vector expression
    else if (UMaterialExpressionConstant2Vector* Const2Expr = Cast<UMaterialExpressionConstant2Vector>(Expr))
    {
        if (ParamName.Equals(TEXT("R"), ESearchCase::IgnoreCase))
        {
            Const2Expr->R = FCString::Atof(*Value);
            bSuccess = true;
        }
        else if (ParamName.Equals(TEXT("G"), ESearchCase::IgnoreCase))
        {
            Const2Expr->G = FCString::Atof(*Value);
            bSuccess = true;
        }
    }
    // Handle TextureCoordinate
    else if (UMaterialExpressionTextureCoordinate* TexCoordExpr = Cast<UMaterialExpressionTextureCoordinate>(Expr))
    {
        if (ParamName.Equals(TEXT("UTiling"), ESearchCase::IgnoreCase))
        {
            TexCoordExpr->UTiling = FCString::Atof(*Value);
            bSuccess = true;
        }
        else if (ParamName.Equals(TEXT("VTiling"), ESearchCase::IgnoreCase))
        {
            TexCoordExpr->VTiling = FCString::Atof(*Value);
            bSuccess = true;
        }
        else if (ParamName.Equals(TEXT("CoordinateIndex"), ESearchCase::IgnoreCase))
        {
            TexCoordExpr->CoordinateIndex = FCString::Atoi(*Value);
            bSuccess = true;
        }
    }
    // Handle ScalarParameter
    else if (UMaterialExpressionScalarParameter* ScalarParam = Cast<UMaterialExpressionScalarParameter>(Expr))
    {
        if (ParamName.Equals(TEXT("DefaultValue"), ESearchCase::IgnoreCase) || ParamName.Equals(TEXT("Value"), ESearchCase::IgnoreCase))
        {
            ScalarParam->DefaultValue = FCString::Atof(*Value);
            bSuccess = true;
        }
        else if (ParamName.Equals(TEXT("ParameterName"), ESearchCase::IgnoreCase) || ParamName.Equals(TEXT("Name"), ESearchCase::IgnoreCase))
        {
            ScalarParam->ParameterName = FName(*Value);
            bSuccess = true;
        }
    }
    // Handle VectorParameter
    else if (UMaterialExpressionVectorParameter* VecParam = Cast<UMaterialExpressionVectorParameter>(Expr))
    {
        if (ParamName.Equals(TEXT("DefaultValue"), ESearchCase::IgnoreCase) || ParamName.Equals(TEXT("Value"), ESearchCase::IgnoreCase))
        {
            FLinearColor Color;
            Color.InitFromString(Value);
            VecParam->DefaultValue = Color;
            bSuccess = true;
        }
        else if (ParamName.Equals(TEXT("ParameterName"), ESearchCase::IgnoreCase) || ParamName.Equals(TEXT("Name"), ESearchCase::IgnoreCase))
        {
            VecParam->ParameterName = FName(*Value);
            bSuccess = true;
        }
    }
    // Handle TextureSample - set texture path
    else if (UMaterialExpressionTextureSample* TexSample = Cast<UMaterialExpressionTextureSample>(Expr))
    {
        if (ParamName.Equals(TEXT("Texture"), ESearchCase::IgnoreCase))
        {
            UTexture* Texture = LoadObject<UTexture>(nullptr, *Value);
            if (Texture)
            {
                TexSample->Texture = Texture;
                bSuccess = true;
            }
        }
    }
    else
    {
        // Generic property set via reflection
        FProperty* Property = Expr->GetClass()->FindPropertyByName(FName(*ParamName));
        if (Property)
        {
            Property->ImportText_Direct(*Value, Property->ContainerPtrToValuePtr<void>(Expr), Expr, PPF_None);
            bSuccess = true;
        }
    }

    // Also try setting Desc for any expression type
    if (!bSuccess && ParamName.Equals(TEXT("Desc"), ESearchCase::IgnoreCase))
    {
        Expr->Desc = Value;
        bSuccess = true;
    }

    Material->PostEditChange();
    Material->MarkPackageDirty();

    return bSuccess;
}

FString UUCLIMaterialLibrary::CompileMaterial(const FString& MaterialPath)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    Material->PreEditChange(nullptr);
    Material->PostEditChange();
    Material->MarkPackageDirty();

    return UCLI_OK(FString());
}

FString UUCLIMaterialLibrary::CreateMaterialInstance(const FString& ParentMaterialPath, const FString& PackagePath, const FString& Name)
{
    UMaterial* ParentMaterial = LoadMaterialAsset(ParentMaterialPath);
    if (!ParentMaterial)
    {
        return UCLI_FAIL("Could not load parent material %s", *ParentMaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath).Hint("Verify the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UMaterialInstanceConstantFactoryNew* Factory = NewObject<UMaterialInstanceConstantFactoryNew>();
    Factory->InitialParent = ParentMaterial;

    UMaterialInstanceConstant* MIC = Cast<UMaterialInstanceConstant>(Factory->FactoryCreateNew(
        UMaterialInstanceConstant::StaticClass(),
        Package,
        FName(*Name),
        RF_Public | RF_Standalone,
        nullptr,
        GWarn
    ));

    if (!MIC)
    {
        return UCLI_FAIL("Failed to create material instance %s", *Name).Hint("Ensure the name does not conflict with an existing asset at the same path");
    }

    FAssetRegistryModule::AssetCreated(MIC);
    MIC->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, MIC, *PackageFileName, SaveArgs);

    return UCLI_OK(MIC->GetPathName());
}

FString UUCLIMaterialLibrary::CreateMaterialFunction(const FString& PackagePath, const FString& Name)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath).Hint("Verify the PackagePath starts with /Game/ and contains no invalid characters");
    }

    UMaterialFunctionFactoryNew* Factory = NewObject<UMaterialFunctionFactoryNew>();
    UMaterialFunction* NewFunc = Cast<UMaterialFunction>(Factory->FactoryCreateNew(
        UMaterialFunction::StaticClass(),
        Package,
        FName(*Name),
        RF_Public | RF_Standalone,
        nullptr,
        GWarn
    ));

    if (!NewFunc)
    {
        return UCLI_FAIL("Failed to create material function %s", *Name).Hint("Ensure the name does not conflict with an existing asset at the same path");
    }

    FAssetRegistryModule::AssetCreated(NewFunc);
    NewFunc->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, NewFunc, *PackageFileName, SaveArgs);

    return UCLI_OK(NewFunc->GetPathName());
}

FString UUCLIMaterialLibrary::AddMaterialFunctionCall(const FString& MaterialPath, const FString& FunctionPath, int32 PosX, int32 PosY)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    UMaterialFunction* MatFunc = LoadObject<UMaterialFunction>(nullptr, *FunctionPath);
    if (!MatFunc)
    {
        return UCLI_FAIL("Could not load material function %s", *FunctionPath).Hint("Use FindAssets with ClassFilter=MaterialFunction to find valid material function paths");
    }

    Material->PreEditChange(nullptr);

    UMaterialExpressionMaterialFunctionCall* FuncCall = NewObject<UMaterialExpressionMaterialFunctionCall>(Material, NAME_None, RF_Transactional);
    FuncCall->MaterialExpressionEditorX = PosX;
    FuncCall->MaterialExpressionEditorY = PosY;
    FuncCall->SetMaterialFunction(MatFunc);

    Material->GetExpressionCollection().AddExpression(FuncCall);

    Material->PostEditChange();
    Material->MarkPackageDirty();

    return UCLI_OK(FuncCall->GetName());
}

bool UUCLIMaterialLibrary::SetMaterialBlendMode(const FString& MaterialPath, const FString& BlendMode)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_BOOL_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    EBlendMode Mode;
    if (BlendMode.Equals(TEXT("Opaque"), ESearchCase::IgnoreCase))
        Mode = BLEND_Opaque;
    else if (BlendMode.Equals(TEXT("Translucent"), ESearchCase::IgnoreCase))
        Mode = BLEND_Translucent;
    else if (BlendMode.Equals(TEXT("Masked"), ESearchCase::IgnoreCase))
        Mode = BLEND_Masked;
    else if (BlendMode.Equals(TEXT("Additive"), ESearchCase::IgnoreCase))
        Mode = BLEND_Additive;
    else if (BlendMode.Equals(TEXT("Modulate"), ESearchCase::IgnoreCase))
        Mode = BLEND_Modulate;
    else if (BlendMode.Equals(TEXT("AlphaComposite"), ESearchCase::IgnoreCase))
        Mode = BLEND_AlphaComposite;
    else
    {
        return UCLI_BOOL_FAIL("Unknown blend mode %s", *BlendMode).Hint("Valid blend modes: Opaque, Masked, Translucent, Additive, Modulate, AlphaComposite");
    }

    Material->PreEditChange(nullptr);
    Material->BlendMode = Mode;
    Material->PostEditChange();
    Material->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIMaterialLibrary::SetMaterialShadingModel(const FString& MaterialPath, const FString& ShadingModel)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_BOOL_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    EMaterialShadingModel Model;
    if (ShadingModel.Equals(TEXT("DefaultLit"), ESearchCase::IgnoreCase))
        Model = MSM_DefaultLit;
    else if (ShadingModel.Equals(TEXT("Unlit"), ESearchCase::IgnoreCase))
        Model = MSM_Unlit;
    else if (ShadingModel.Equals(TEXT("Subsurface"), ESearchCase::IgnoreCase))
        Model = MSM_Subsurface;
    else if (ShadingModel.Equals(TEXT("ClearCoat"), ESearchCase::IgnoreCase))
        Model = MSM_ClearCoat;
    else if (ShadingModel.Equals(TEXT("SubsurfaceProfile"), ESearchCase::IgnoreCase))
        Model = MSM_SubsurfaceProfile;
    else if (ShadingModel.Equals(TEXT("TwoSidedFoliage"), ESearchCase::IgnoreCase))
        Model = MSM_TwoSidedFoliage;
    else if (ShadingModel.Equals(TEXT("Hair"), ESearchCase::IgnoreCase))
        Model = MSM_Hair;
    else if (ShadingModel.Equals(TEXT("Cloth"), ESearchCase::IgnoreCase))
        Model = MSM_Cloth;
    else if (ShadingModel.Equals(TEXT("Eye"), ESearchCase::IgnoreCase))
        Model = MSM_Eye;
    else if (ShadingModel.Equals(TEXT("SingleLayerWater"), ESearchCase::IgnoreCase))
        Model = MSM_SingleLayerWater;
    else if (ShadingModel.Equals(TEXT("ThinTranslucent"), ESearchCase::IgnoreCase))
        Model = MSM_ThinTranslucent;
    else
    {
        return UCLI_BOOL_FAIL("Unknown shading model %s", *ShadingModel).Hint("Valid shading models: DefaultLit, Unlit, Subsurface, ClearCoat, SubsurfaceProfile, TwoSidedFoliage, Hair, Cloth, Eye, SingleLayerWater, ThinTranslucent");
    }

    Material->PreEditChange(nullptr);
    Material->SetShadingModel(Model);
    Material->PostEditChange();
    Material->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIMaterialLibrary::SetMaterialTwoSided(const FString& MaterialPath, bool bTwoSided)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_BOOL_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    Material->PreEditChange(nullptr);
    Material->TwoSided = bTwoSided;
    Material->PostEditChange();
    Material->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLIMaterialLibrary::AddTextureParameter(const FString& MaterialPath, const FString& ParameterName, int32 PosX, int32 PosY)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    Material->PreEditChange(nullptr);

    UMaterialExpressionTextureSampleParameter2D* TexParam = NewObject<UMaterialExpressionTextureSampleParameter2D>(Material, NAME_None, RF_Transactional);
    TexParam->ParameterName = FName(*ParameterName);
    TexParam->MaterialExpressionEditorX = PosX;
    TexParam->MaterialExpressionEditorY = PosY;

    Material->GetExpressionCollection().AddExpression(TexParam);

    Material->PostEditChange();
    Material->MarkPackageDirty();

    return UCLI_OK(TexParam->GetName());
}

FString UUCLIMaterialLibrary::AddScalarParameter(const FString& MaterialPath, const FString& ParameterName, float DefaultValue, int32 PosX, int32 PosY)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    Material->PreEditChange(nullptr);

    UMaterialExpressionScalarParameter* ScalarParam = NewObject<UMaterialExpressionScalarParameter>(Material, NAME_None, RF_Transactional);
    ScalarParam->ParameterName = FName(*ParameterName);
    ScalarParam->DefaultValue = DefaultValue;
    ScalarParam->MaterialExpressionEditorX = PosX;
    ScalarParam->MaterialExpressionEditorY = PosY;

    Material->GetExpressionCollection().AddExpression(ScalarParam);

    Material->PostEditChange();
    Material->MarkPackageDirty();

    return UCLI_OK(ScalarParam->GetName());
}

FString UUCLIMaterialLibrary::AddVectorParameter(const FString& MaterialPath, const FString& ParameterName, float R, float G, float B, float A, int32 PosX, int32 PosY)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    Material->PreEditChange(nullptr);

    UMaterialExpressionVectorParameter* VecParam = NewObject<UMaterialExpressionVectorParameter>(Material, NAME_None, RF_Transactional);
    VecParam->ParameterName = FName(*ParameterName);
    VecParam->DefaultValue = FLinearColor(R, G, B, A);
    VecParam->MaterialExpressionEditorX = PosX;
    VecParam->MaterialExpressionEditorY = PosY;

    Material->GetExpressionCollection().AddExpression(VecParam);

    Material->PostEditChange();
    Material->MarkPackageDirty();

    return UCLI_OK(VecParam->GetName());
}

bool UUCLIMaterialLibrary::SetMaterialInstanceScalarParam(const FString& InstancePath, const FString& ParameterName, float Value)
{
    UMaterialInstanceConstant* MIC = LoadObject<UMaterialInstanceConstant>(nullptr, *InstancePath);
    if (!MIC)
    {
        return UCLI_BOOL_FAIL("Could not load material instance %s", *InstancePath).Hint("Use FindAssets with ClassFilter=MaterialInstanceConstant to find valid material instance paths");
    }

    MIC->SetScalarParameterValueEditorOnly(FMaterialParameterInfo(FName(*ParameterName)), Value);
    MIC->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIMaterialLibrary::SetMaterialInstanceVectorParam(const FString& InstancePath, const FString& ParameterName, float R, float G, float B, float A)
{
    UMaterialInstanceConstant* MIC = LoadObject<UMaterialInstanceConstant>(nullptr, *InstancePath);
    if (!MIC)
    {
        return UCLI_BOOL_FAIL("Could not load material instance %s", *InstancePath).Hint("Use FindAssets with ClassFilter=MaterialInstanceConstant to find valid material instance paths");
    }

    MIC->SetVectorParameterValueEditorOnly(FMaterialParameterInfo(FName(*ParameterName)), FLinearColor(R, G, B, A));
    MIC->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIMaterialLibrary::SetMaterialInstanceTextureParam(const FString& InstancePath, const FString& ParameterName, const FString& TexturePath)
{
    UMaterialInstanceConstant* MIC = LoadObject<UMaterialInstanceConstant>(nullptr, *InstancePath);
    if (!MIC)
    {
        return UCLI_BOOL_FAIL("Could not load material instance %s", *InstancePath).Hint("Use FindAssets with ClassFilter=MaterialInstanceConstant to find valid material instance paths");
    }

    UTexture* Texture = LoadObject<UTexture>(nullptr, *TexturePath);
    if (!Texture)
    {
        return UCLI_BOOL_FAIL("Could not load texture %s", *TexturePath).Hint("Use FindAssets with ClassFilter=Texture2D to find valid texture paths");
    }

    MIC->SetTextureParameterValueEditorOnly(FMaterialParameterInfo(FName(*ParameterName)), Texture);
    MIC->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLIMaterialLibrary::ListMaterialExpressions(const FString& MaterialPath)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    TArray<FString> Names;
    for (UMaterialExpression* Expr : Material->GetExpressions())
    {
        if (Expr)
        {
            Names.Add(Expr->GetName());
        }
    }

    return UCLI_OK(FString::Join(Names, TEXT(",")));
}

bool UUCLIMaterialLibrary::DeleteMaterialExpression(const FString& MaterialPath, const FString& ExpressionName)
{
    UMaterial* Material = LoadMaterialAsset(MaterialPath);
    if (!Material)
    {
        return UCLI_BOOL_FAIL("Could not load material %s", *MaterialPath).Hint("Use FindAssets with ClassFilter=Material to find valid material paths");
    }

    UMaterialExpression* Expr = FindExpressionByName(Material, ExpressionName);
    if (!Expr)
    {
        return UCLI_BOOL_FAIL("Could not find expression %s in material %s", *ExpressionName, *MaterialPath).Hint("Use ListMaterialExpressions to see available expression names in this material");
    }

    Material->PreEditChange(nullptr);
    Material->GetExpressionCollection().RemoveExpression(Expr);
    Material->PostEditChange();
    Material->MarkPackageDirty();

    return UCLI_BOOL_OK();
}
