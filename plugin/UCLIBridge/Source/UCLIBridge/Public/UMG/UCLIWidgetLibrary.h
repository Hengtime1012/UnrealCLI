#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIWidgetLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIWidgetLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a new Widget Blueprint. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateWidgetBlueprint(const FString& PackagePath, const FString& Name);

    /** Add a widget to a Widget Blueprint under a parent. Returns the widget name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddWidget(const FString& WidgetBPPath, const FString& ParentName, const FString& WidgetClassName, const FString& WidgetName);

    /** Set a property on a widget within a Widget Blueprint. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWidgetProperty(const FString& WidgetBPPath, const FString& WidgetName, const FString& PropertyName, const FString& ValueJson);

    /** Remove a widget from a Widget Blueprint. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveWidget(const FString& WidgetBPPath, const FString& WidgetName);

    /** Sets widget visibility (Visible, Hidden, Collapsed). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWidgetVisibility(const FString& WidgetBPPath, const FString& WidgetName, const FString& Visibility);

    /** Sets widget slot position. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWidgetPosition(const FString& WidgetBPPath, const FString& WidgetName, float X, float Y);

    /** Sets widget slot size. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWidgetSize(const FString& WidgetBPPath, const FString& WidgetName, float Width, float Height);

    /** Sets widget alignment. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWidgetAlignment(const FString& WidgetBPPath, const FString& WidgetName, float AlignX, float AlignY);

    /** Sets widget anchor presets (min/max). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWidgetAnchors(const FString& WidgetBPPath, const FString& WidgetName, float MinX, float MinY, float MaxX, float MaxY);

    /** Creates a widget animation. Returns animation name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddWidgetAnimation(const FString& WidgetBPPath, const FString& AnimationName, float Duration = 1.0f);

    /** Sets text on a TextBlock widget. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetTextBlockText(const FString& WidgetBPPath, const FString& WidgetName, const FString& Text);

    /** Sets font size on a TextBlock widget. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetTextBlockFont(const FString& WidgetBPPath, const FString& WidgetName, int32 FontSize);

    /** Sets the brush texture on an Image widget. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetImageBrush(const FString& WidgetBPPath, const FString& WidgetName, const FString& TexturePath);

    /** Sets button style colors (Normal, Hovered, Pressed) using "R,G,B,A" string format. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetButtonStyle(const FString& WidgetBPPath, const FString& WidgetName, const FString& NormalTint, const FString& HoveredTint, const FString& PressedTint);

    /** Lists all widgets in the hierarchy. Returns comma-separated names. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListWidgets(const FString& WidgetBPPath);

    /** Sets the z-order of a widget in a CanvasPanel. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetWidgetZOrder(const FString& WidgetBPPath, const FString& WidgetName, int32 ZOrder);

    /** Sets the progress bar fill percent (0.0 to 1.0). */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetProgressBarPercent(const FString& WidgetBPPath, const FString& WidgetName, float Percent);

    /** Reorders a widget in its parent panel. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool MoveWidgetToIndex(const FString& WidgetBPPath, const FString& WidgetName, int32 NewIndex);
};
