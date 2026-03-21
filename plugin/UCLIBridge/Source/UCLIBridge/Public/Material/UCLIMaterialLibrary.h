#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIMaterialLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIMaterialLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a new Material asset. Returns asset path on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateMaterial(const FString& PackagePath, const FString& Name);

    /** Add a material expression node. ExpressionClass: TextureSample, Constant, Constant3Vector, Multiply, Add, Lerp, etc. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddExpression(const FString& MaterialPath, const FString& ExpressionClass, int32 PosX, int32 PosY);

    /** Connect expressions or connect to material output. ToInput can be a material property (BaseColor, Normal, etc.) or expression name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool ConnectExpression(const FString& MaterialPath, const FString& FromExpr, int32 OutputIndex, const FString& ToInput, int32 InputIndex);

    /** Set a parameter on a material expression (e.g., R/G/B for Constant3Vector, Const for Constant). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetExpressionParam(const FString& MaterialPath, const FString& ExpressionName, const FString& ParamName, const FString& Value);

    /** Recompile the material. Returns empty on success, error message on failure. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CompileMaterial(const FString& MaterialPath);

    /** Create a Material Instance from a parent material. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateMaterialInstance(const FString& ParentMaterialPath, const FString& PackagePath, const FString& Name);

    /** Create a Material Function asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateMaterialFunction(const FString& PackagePath, const FString& Name);

    /** Add a MaterialFunctionCall expression referencing a material function. Returns expression name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddMaterialFunctionCall(const FString& MaterialPath, const FString& FunctionPath, int32 PosX, int32 PosY);

    /** Set blend mode (Opaque, Translucent, Masked, Additive, Modulate, AlphaComposite). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMaterialBlendMode(const FString& MaterialPath, const FString& BlendMode);

    /** Set shading model (DefaultLit, Unlit, Subsurface, ClearCoat, SubsurfaceProfile, TwoSidedFoliage, Hair, Cloth, Eye, etc.). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMaterialShadingModel(const FString& MaterialPath, const FString& ShadingModel);

    /** Set two-sided rendering on a material. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMaterialTwoSided(const FString& MaterialPath, bool bTwoSided);

    /** Add a TextureSampleParameter2D expression. Returns expression name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddTextureParameter(const FString& MaterialPath, const FString& ParameterName, int32 PosX, int32 PosY);

    /** Add a ScalarParameter expression with a default value. Returns expression name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddScalarParameter(const FString& MaterialPath, const FString& ParameterName, float DefaultValue, int32 PosX, int32 PosY);

    /** Add a VectorParameter expression with default RGBA. Returns expression name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddVectorParameter(const FString& MaterialPath, const FString& ParameterName, float R, float G, float B, float A, int32 PosX, int32 PosY);

    /** Set a scalar parameter on a material instance. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMaterialInstanceScalarParam(const FString& InstancePath, const FString& ParameterName, float Value);

    /** Set a vector parameter on a material instance. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMaterialInstanceVectorParam(const FString& InstancePath, const FString& ParameterName, float R, float G, float B, float A);

    /** Set a texture parameter on a material instance. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetMaterialInstanceTextureParam(const FString& InstancePath, const FString& ParameterName, const FString& TexturePath);

    /** List all expressions in a material. Returns comma-separated names. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListMaterialExpressions(const FString& MaterialPath);

    /** Delete an expression from a material by name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool DeleteMaterialExpression(const FString& MaterialPath, const FString& ExpressionName);

private:
    static UMaterial* LoadMaterialAsset(const FString& MaterialPath);
    static UMaterialExpression* FindExpressionByName(UMaterial* Material, const FString& ExpressionName);
};
