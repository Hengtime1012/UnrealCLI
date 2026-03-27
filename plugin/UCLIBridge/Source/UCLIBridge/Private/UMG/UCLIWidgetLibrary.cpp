#include "UMG/UCLIWidgetLibrary.h"

#include "WidgetBlueprint.h"
#include "Blueprint/WidgetTree.h"
#include "Blueprint/UserWidget.h"
#include "Components/Widget.h"
#include "Components/PanelWidget.h"
#include "Components/CanvasPanel.h"
#include "Components/CanvasPanelSlot.h"
#include "Animation/WidgetAnimation.h"
#include "MovieScene.h"
#include "Components/VerticalBox.h"
#include "Components/HorizontalBox.h"
#include "Components/Button.h"
#include "Components/TextBlock.h"
#include "Components/Image.h"
#include "Components/EditableTextBox.h"
#include "Components/CheckBox.h"
#include "Components/Slider.h"
#include "Components/ProgressBar.h"
#include "Components/ComboBoxString.h"
#include "Components/ScrollBox.h"
#include "Components/Border.h"
#include "Components/GridPanel.h"
#include "Components/UniformGridPanel.h"
#include "Components/WidgetSwitcher.h"
#include "Components/SizeBox.h"
#include "Components/ScaleBox.h"
#include "Components/Spacer.h"
#include "Components/Overlay.h"
#include "Components/WrapBox.h"
#include "Components/RichTextBlock.h"
#include "Components/CircularThrobber.h"
#include "Components/Throbber.h"
#include "Components/ListView.h"
#include "Components/TileView.h"
#include "Components/TreeView.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "Kismet2/BlueprintEditorUtils.h"
#include "UObject/SavePackage.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Dom/JsonObject.h"
#include "UCLIResponse.h"

// Parse a color string in "R,G,B,A" or "R,G,B" format into FLinearColor
static bool ParseColorString(const FString& ColorStr, FLinearColor& OutColor)
{
    TArray<FString> Parts;
    ColorStr.ParseIntoArray(Parts, TEXT(","));
    if (Parts.Num() < 3)
    {
        return false;
    }
    OutColor.R = FCString::Atof(*Parts[0].TrimStartAndEnd());
    OutColor.G = FCString::Atof(*Parts[1].TrimStartAndEnd());
    OutColor.B = FCString::Atof(*Parts[2].TrimStartAndEnd());
    OutColor.A = Parts.Num() >= 4 ? FCString::Atof(*Parts[3].TrimStartAndEnd()) : 1.0f;
    return true;
}

static UClass* ResolveWidgetClass(const FString& ClassName)
{
    // Map common names to widget classes
    if (ClassName.Equals(TEXT("CanvasPanel"), ESearchCase::IgnoreCase))
        return UCanvasPanel::StaticClass();
    if (ClassName.Equals(TEXT("VerticalBox"), ESearchCase::IgnoreCase))
        return UVerticalBox::StaticClass();
    if (ClassName.Equals(TEXT("HorizontalBox"), ESearchCase::IgnoreCase))
        return UHorizontalBox::StaticClass();
    if (ClassName.Equals(TEXT("Button"), ESearchCase::IgnoreCase))
        return UButton::StaticClass();
    if (ClassName.Equals(TEXT("TextBlock"), ESearchCase::IgnoreCase) || ClassName.Equals(TEXT("Text"), ESearchCase::IgnoreCase))
        return UTextBlock::StaticClass();
    if (ClassName.Equals(TEXT("Image"), ESearchCase::IgnoreCase))
        return UImage::StaticClass();
    if (ClassName.Equals(TEXT("EditableTextBox"), ESearchCase::IgnoreCase) || ClassName.Equals(TEXT("TextBox"), ESearchCase::IgnoreCase))
        return UEditableTextBox::StaticClass();
    if (ClassName.Equals(TEXT("CheckBox"), ESearchCase::IgnoreCase))
        return UCheckBox::StaticClass();
    if (ClassName.Equals(TEXT("Slider"), ESearchCase::IgnoreCase))
        return USlider::StaticClass();
    if (ClassName.Equals(TEXT("ProgressBar"), ESearchCase::IgnoreCase))
        return UProgressBar::StaticClass();
    if (ClassName.Equals(TEXT("ComboBox"), ESearchCase::IgnoreCase) || ClassName.Equals(TEXT("ComboBoxString"), ESearchCase::IgnoreCase))
        return UComboBoxString::StaticClass();
    if (ClassName.Equals(TEXT("ScrollBox"), ESearchCase::IgnoreCase))
        return UScrollBox::StaticClass();
    if (ClassName.Equals(TEXT("Border"), ESearchCase::IgnoreCase))
        return UBorder::StaticClass();
    if (ClassName.Equals(TEXT("GridPanel"), ESearchCase::IgnoreCase))
        return UGridPanel::StaticClass();
    if (ClassName.Equals(TEXT("UniformGridPanel"), ESearchCase::IgnoreCase))
        return UUniformGridPanel::StaticClass();
    if (ClassName.Equals(TEXT("WidgetSwitcher"), ESearchCase::IgnoreCase))
        return UWidgetSwitcher::StaticClass();
    if (ClassName.Equals(TEXT("SizeBox"), ESearchCase::IgnoreCase))
        return USizeBox::StaticClass();
    if (ClassName.Equals(TEXT("ScaleBox"), ESearchCase::IgnoreCase))
        return UScaleBox::StaticClass();
    if (ClassName.Equals(TEXT("Spacer"), ESearchCase::IgnoreCase))
        return USpacer::StaticClass();
    if (ClassName.Equals(TEXT("Overlay"), ESearchCase::IgnoreCase))
        return UOverlay::StaticClass();
    if (ClassName.Equals(TEXT("WrapBox"), ESearchCase::IgnoreCase))
        return UWrapBox::StaticClass();
    if (ClassName.Equals(TEXT("RichTextBlock"), ESearchCase::IgnoreCase))
        return URichTextBlock::StaticClass();
    if (ClassName.Equals(TEXT("CircularThrobber"), ESearchCase::IgnoreCase))
        return UCircularThrobber::StaticClass();
    if (ClassName.Equals(TEXT("Throbber"), ESearchCase::IgnoreCase))
        return UThrobber::StaticClass();

    // Try to find dynamically
    UClass* FoundClass = FindObject<UClass>(nullptr, *ClassName);
    if (FoundClass && FoundClass->IsChildOf(UWidget::StaticClass()))
    {
        return FoundClass;
    }

    // Try with U prefix
    FString PrefixedName = TEXT("U") + ClassName;
    FoundClass = FindObject<UClass>(nullptr, *PrefixedName);
    if (FoundClass && FoundClass->IsChildOf(UWidget::StaticClass()))
    {
        return FoundClass;
    }

    return nullptr;
}

FString UUCLIWidgetLibrary::CreateWidgetBlueprint(const FString& PackagePath, const FString& Name)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;

    IAssetTools& AssetTools = FModuleManager::LoadModuleChecked<FAssetToolsModule>("AssetTools").Get();

    UWidgetBlueprint* NewWidgetBP = Cast<UWidgetBlueprint>(
        AssetTools.CreateAsset(Name, UCLISanitizePath(PackagePath), UWidgetBlueprint::StaticClass(), nullptr)
    );

    if (!NewWidgetBP)
    {
        // Fallback: manual creation
        UPackage* Package = CreatePackage(*FullPath);
        if (!Package)
        {
            return UCLI_FAIL("Failed to create package %s", *FullPath)
                .Hint("Ensure the package path is valid, e.g. /Game/UI");
        }

        NewWidgetBP = NewObject<UWidgetBlueprint>(Package, FName(*Name), RF_Public | RF_Standalone);
        if (!NewWidgetBP)
        {
            return UCLI_FAIL("Failed to create widget blueprint %s", *Name)
                .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to check for existing widgets");
        }

        FAssetRegistryModule::AssetCreated(NewWidgetBP);
    }

    // Ensure the widget tree has a root canvas
    if (NewWidgetBP->WidgetTree)
    {
        if (!NewWidgetBP->WidgetTree->RootWidget)
        {
            UCanvasPanel* RootCanvas = NewWidgetBP->WidgetTree->ConstructWidget<UCanvasPanel>(UCanvasPanel::StaticClass(), FName(TEXT("RootCanvas")));
            NewWidgetBP->WidgetTree->RootWidget = RootCanvas;
        }
    }

    NewWidgetBP->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(NewWidgetBP->GetPackage(), NewWidgetBP, *PackageFileName, SaveArgs);

    return UCLI_OK(NewWidgetBP->GetPathName());
}

FString UUCLIWidgetLibrary::AddWidget(const FString& WidgetBPPath, const FString& ParentName, const FString& WidgetClassName, const FString& WidgetName)
{
    UWidgetBlueprint* WidgetBP = LoadObject<UWidgetBlueprint>(nullptr, *WidgetBPPath);
    if (!WidgetBP)
    {
        return UCLI_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }

    UWidgetTree* WidgetTree = WidgetBP->WidgetTree;
    if (!WidgetTree)
    {
        return UCLI_FAIL("No widget tree in %s", *WidgetBPPath)
            .Hint("The widget blueprint may be corrupt. Try recreating it with CreateWidgetBlueprint");
    }

    UClass* WidgetClass = ResolveWidgetClass(WidgetClassName);
    if (!WidgetClass)
    {
        return UCLI_FAIL("Could not resolve widget class %s", *WidgetClassName)
            .Hint("Valid widget classes: TextBlock, Button, Image, ProgressBar, Slider, CheckBox, ComboBox, Border, CanvasPanel, VerticalBox, HorizontalBox");
    }

    // Find parent widget
    UPanelWidget* ParentWidget = nullptr;
    if (ParentName.IsEmpty() || ParentName.Equals(TEXT("Root"), ESearchCase::IgnoreCase))
    {
        ParentWidget = Cast<UPanelWidget>(WidgetTree->RootWidget);
    }
    else
    {
        WidgetTree->ForEachWidget([&](UWidget* Widget)
        {
            if (Widget && Widget->GetName() == ParentName)
            {
                ParentWidget = Cast<UPanelWidget>(Widget);
            }
        });
    }

    if (!ParentWidget)
    {
        return UCLI_FAIL("Could not find parent widget %s", *ParentName)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    // Create the new widget
    UWidget* NewWidget = WidgetTree->ConstructWidget<UWidget>(WidgetClass, FName(*WidgetName));
    if (!NewWidget)
    {
        return UCLI_FAIL("Failed to construct widget %s of class %s", *WidgetName, *WidgetClassName)
            .Hint("Valid widget classes: TextBlock, Button, Image, ProgressBar, Slider, CheckBox, ComboBox, Border, CanvasPanel, VerticalBox, HorizontalBox");
    }

    UPanelSlot* Slot = ParentWidget->AddChild(NewWidget);
    if (!Slot)
    {
        return UCLI_FAIL("Failed to add widget %s to parent %s", *WidgetName, *ParentName)
            .Hint("The parent widget may not support children. Use a panel widget like CanvasPanel, VerticalBox, or HorizontalBox as parent");
    }

    WidgetBP->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBP);

    return UCLI_OK(NewWidget->GetName());
}

bool UUCLIWidgetLibrary::SetWidgetProperty(const FString& WidgetBPPath, const FString& WidgetName, const FString& PropertyName, const FString& ValueJson)
{
    UWidgetBlueprint* WidgetBP = LoadObject<UWidgetBlueprint>(nullptr, *WidgetBPPath);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }

    // Find the widget by name
    UWidget* TargetWidget = nullptr;
    WidgetBP->WidgetTree->ForEachWidget([&](UWidget* Widget)
    {
        if (Widget && Widget->GetName() == WidgetName)
        {
            TargetWidget = Widget;
        }
    });

    if (!TargetWidget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    // Handle common widget-specific properties
    FString ValueStr = ValueJson;

    // Try to parse JSON
    TSharedPtr<FJsonObject> JsonObject;
    TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(ValueJson);
    if (FJsonSerializer::Deserialize(Reader, JsonObject) && JsonObject.IsValid())
    {
        if (JsonObject->HasField(TEXT("Value")))
        {
            ValueStr = JsonObject->GetStringField(TEXT("Value"));
        }
    }

    // Handle TextBlock-specific properties
    if (UTextBlock* TextBlock = Cast<UTextBlock>(TargetWidget))
    {
        if (PropertyName.Equals(TEXT("Text"), ESearchCase::IgnoreCase))
        {
            TextBlock->SetText(FText::FromString(ValueStr));
            WidgetBP->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    // Handle Button-specific properties
    if (UButton* Button = Cast<UButton>(TargetWidget))
    {
        if (PropertyName.Equals(TEXT("IsEnabled"), ESearchCase::IgnoreCase))
        {
            Button->SetIsEnabled(ValueStr.Equals(TEXT("true"), ESearchCase::IgnoreCase));
            WidgetBP->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    // Handle ProgressBar
    if (UProgressBar* PBar = Cast<UProgressBar>(TargetWidget))
    {
        if (PropertyName.Equals(TEXT("Percent"), ESearchCase::IgnoreCase))
        {
            PBar->SetPercent(FCString::Atof(*ValueStr));
            WidgetBP->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    // Handle Slider
    if (USlider* SliderWidget = Cast<USlider>(TargetWidget))
    {
        if (PropertyName.Equals(TEXT("Value"), ESearchCase::IgnoreCase))
        {
            SliderWidget->SetValue(FCString::Atof(*ValueStr));
            WidgetBP->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    // Common widget properties
    if (PropertyName.Equals(TEXT("Visibility"), ESearchCase::IgnoreCase))
    {
        if (ValueStr.Equals(TEXT("Visible"), ESearchCase::IgnoreCase))
            TargetWidget->SetVisibility(ESlateVisibility::Visible);
        else if (ValueStr.Equals(TEXT("Hidden"), ESearchCase::IgnoreCase))
            TargetWidget->SetVisibility(ESlateVisibility::Hidden);
        else if (ValueStr.Equals(TEXT("Collapsed"), ESearchCase::IgnoreCase))
            TargetWidget->SetVisibility(ESlateVisibility::Collapsed);
        else if (ValueStr.Equals(TEXT("HitTestInvisible"), ESearchCase::IgnoreCase))
            TargetWidget->SetVisibility(ESlateVisibility::HitTestInvisible);
        else if (ValueStr.Equals(TEXT("SelfHitTestInvisible"), ESearchCase::IgnoreCase))
            TargetWidget->SetVisibility(ESlateVisibility::SelfHitTestInvisible);

        WidgetBP->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    if (PropertyName.Equals(TEXT("IsEnabled"), ESearchCase::IgnoreCase))
    {
        TargetWidget->SetIsEnabled(ValueStr.Equals(TEXT("true"), ESearchCase::IgnoreCase));
        WidgetBP->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    if (PropertyName.Equals(TEXT("ToolTipText"), ESearchCase::IgnoreCase))
    {
        TargetWidget->SetToolTipText(FText::FromString(ValueStr));
        WidgetBP->MarkPackageDirty();
        return UCLI_BOOL_OK();
    }

    // Generic property set via reflection
    FProperty* Property = TargetWidget->GetClass()->FindPropertyByName(FName(*PropertyName));
    if (Property)
    {
        TargetWidget->PreEditChange(Property);
        bool bResult = Property->ImportText_Direct(*ValueStr, Property->ContainerPtrToValuePtr<void>(TargetWidget), TargetWidget, PPF_None) != nullptr;
        FPropertyChangedEvent ChangedEvent(Property);
        TargetWidget->PostEditChangeProperty(ChangedEvent);

        if (bResult)
        {
            WidgetBP->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
        return UCLI_BOOL_FAIL("Failed to set property %s on widget %s via reflection", *PropertyName, *WidgetName)
            .Hint("The property value format may be incorrect. Check UE documentation for the expected format");
    }

    return UCLI_BOOL_FAIL("Property %s not found on widget %s", *PropertyName, *WidgetName)
        .Hint("Use DescribeObject to discover valid property names for this widget type");
}

bool UUCLIWidgetLibrary::RemoveWidget(const FString& WidgetBPPath, const FString& WidgetName)
{
    UWidgetBlueprint* WidgetBP = LoadObject<UWidgetBlueprint>(nullptr, *WidgetBPPath);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }

    UWidget* TargetWidget = nullptr;
    WidgetBP->WidgetTree->ForEachWidget([&](UWidget* Widget)
    {
        if (Widget && Widget->GetName() == WidgetName)
        {
            TargetWidget = Widget;
        }
    });

    if (!TargetWidget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    // Remove from parent if it has one
    if (TargetWidget->GetParent())
    {
        TargetWidget->GetParent()->RemoveChild(TargetWidget);
    }

    // Remove from widget tree
    bool bResult = WidgetBP->WidgetTree->RemoveWidget(TargetWidget);

    if (bResult)
    {
        WidgetBP->MarkPackageDirty();
        FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBP);
        return UCLI_BOOL_OK();
    }

    return UCLI_BOOL_FAIL("Failed to remove widget %s from widget tree", *WidgetName)
        .Hint("The widget may be the root widget which cannot be removed");
}

// Helper: load widget BP and find a named widget
static UWidget* FindWidgetInBP(const FString& WidgetBPPath, const FString& WidgetName, UWidgetBlueprint*& OutBP)
{
    OutBP = LoadObject<UWidgetBlueprint>(nullptr, *WidgetBPPath);
    if (!OutBP || !OutBP->WidgetTree)
    {
        return nullptr;
    }

    UWidget* TargetWidget = nullptr;
    OutBP->WidgetTree->ForEachWidget([&](UWidget* Widget)
    {
        if (Widget && Widget->GetName() == WidgetName)
        {
            TargetWidget = Widget;
        }
    });

    return TargetWidget;
}

bool UUCLIWidgetLibrary::SetWidgetVisibility(const FString& WidgetBPPath, const FString& WidgetName, const FString& Visibility)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    if (Visibility.Equals(TEXT("Visible"), ESearchCase::IgnoreCase))
        Widget->SetVisibility(ESlateVisibility::Visible);
    else if (Visibility.Equals(TEXT("Hidden"), ESearchCase::IgnoreCase))
        Widget->SetVisibility(ESlateVisibility::Hidden);
    else if (Visibility.Equals(TEXT("Collapsed"), ESearchCase::IgnoreCase))
        Widget->SetVisibility(ESlateVisibility::Collapsed);
    else if (Visibility.Equals(TEXT("HitTestInvisible"), ESearchCase::IgnoreCase))
        Widget->SetVisibility(ESlateVisibility::HitTestInvisible);
    else if (Visibility.Equals(TEXT("SelfHitTestInvisible"), ESearchCase::IgnoreCase))
        Widget->SetVisibility(ESlateVisibility::SelfHitTestInvisible);
    else
    {
        return UCLI_BOOL_FAIL("Unknown visibility '%s'", *Visibility)
            .Hint("Valid values: Visible, Hidden, Collapsed, HitTestInvisible, SelfHitTestInvisible");
    }

    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIWidgetLibrary::SetWidgetPosition(const FString& WidgetBPPath, const FString& WidgetName, float X, float Y)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UCanvasPanelSlot* CanvasSlot = Cast<UCanvasPanelSlot>(Widget->Slot);
    if (!CanvasSlot)
    {
        return UCLI_BOOL_FAIL("Widget %s is not in a CanvasPanel", *WidgetName)
            .Hint("SetWidgetPosition only works for widgets inside a CanvasPanel. Use a CanvasPanel as the parent");
    }

    CanvasSlot->SetPosition(FVector2D(X, Y));
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIWidgetLibrary::SetWidgetSize(const FString& WidgetBPPath, const FString& WidgetName, float Width, float Height)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UCanvasPanelSlot* CanvasSlot = Cast<UCanvasPanelSlot>(Widget->Slot);
    if (!CanvasSlot)
    {
        return UCLI_BOOL_FAIL("Widget %s is not in a CanvasPanel", *WidgetName)
            .Hint("SetWidgetSize only works for widgets inside a CanvasPanel. Use a CanvasPanel as the parent");
    }

    CanvasSlot->SetSize(FVector2D(Width, Height));
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIWidgetLibrary::SetWidgetAlignment(const FString& WidgetBPPath, const FString& WidgetName, float AlignX, float AlignY)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UCanvasPanelSlot* CanvasSlot = Cast<UCanvasPanelSlot>(Widget->Slot);
    if (!CanvasSlot)
    {
        return UCLI_BOOL_FAIL("Widget %s is not in a CanvasPanel", *WidgetName)
            .Hint("SetWidgetAlignment only works for widgets inside a CanvasPanel. Use a CanvasPanel as the parent");
    }

    CanvasSlot->SetAlignment(FVector2D(AlignX, AlignY));
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIWidgetLibrary::SetWidgetAnchors(const FString& WidgetBPPath, const FString& WidgetName, float MinX, float MinY, float MaxX, float MaxY)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UCanvasPanelSlot* CanvasSlot = Cast<UCanvasPanelSlot>(Widget->Slot);
    if (!CanvasSlot)
    {
        return UCLI_BOOL_FAIL("Widget %s is not in a CanvasPanel", *WidgetName)
            .Hint("SetWidgetAnchors only works for widgets inside a CanvasPanel. Use a CanvasPanel as the parent");
    }

    FAnchors Anchors;
    Anchors.Minimum = FVector2D(MinX, MinY);
    Anchors.Maximum = FVector2D(MaxX, MaxY);
    CanvasSlot->SetAnchors(Anchors);
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLIWidgetLibrary::AddWidgetAnimation(const FString& WidgetBPPath, const FString& AnimationName, float Duration)
{
    UWidgetBlueprint* WidgetBP = LoadObject<UWidgetBlueprint>(nullptr, *WidgetBPPath);
    if (!WidgetBP)
    {
        return UCLI_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }

    // Check if animation already exists
    for (UWidgetAnimation* Anim : WidgetBP->Animations)
    {
        if (Anim && Anim->GetName() == AnimationName)
        {
            return UCLI_OK(Anim->GetName());
        }
    }

    // Create new widget animation
    UWidgetAnimation* NewAnim = NewObject<UWidgetAnimation>(WidgetBP, FName(*AnimationName), RF_Transactional);
    if (!NewAnim)
    {
        return UCLI_FAIL("Failed to create widget animation %s", *AnimationName)
            .Hint("Ensure the animation name is valid and unique");
    }

    // Initialize the movie scene with the specified duration
    UMovieScene* MovieScene = NewObject<UMovieScene>(NewAnim, FName(*(AnimationName + TEXT("_MovieScene"))));
    if (MovieScene)
    {
        FFrameRate TickResolution = MovieScene->GetTickResolution();
        FFrameNumber EndFrame = (Duration * TickResolution).FloorToFrame();
        MovieScene->SetPlaybackRange(FFrameNumber(0), EndFrame.Value);
        NewAnim->MovieScene = MovieScene;

        // Set a display label for the animation
        MovieScene->SetDisplayRate(FFrameRate(30, 1));
    }

    WidgetBP->Animations.Add(NewAnim);
    WidgetBP->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBP);

    return UCLI_OK(NewAnim->GetName());
}

bool UUCLIWidgetLibrary::SetTextBlockText(const FString& WidgetBPPath, const FString& WidgetName, const FString& Text)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UTextBlock* TextBlock = Cast<UTextBlock>(Widget);
    if (!TextBlock)
    {
        return UCLI_BOOL_FAIL("Widget %s is not a TextBlock", *WidgetName)
            .Hint("Use AddWidget with WidgetClassName=TextBlock to create a TextBlock first");
    }

    TextBlock->SetText(FText::FromString(Text));
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIWidgetLibrary::SetTextBlockFont(const FString& WidgetBPPath, const FString& WidgetName, int32 FontSize)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UTextBlock* TextBlock = Cast<UTextBlock>(Widget);
    if (!TextBlock)
    {
        return UCLI_BOOL_FAIL("Widget %s is not a TextBlock", *WidgetName)
            .Hint("Use AddWidget with WidgetClassName=TextBlock to create a TextBlock first");
    }

    FSlateFontInfo FontInfo = TextBlock->GetFont();
    FontInfo.Size = FontSize;
    TextBlock->SetFont(FontInfo);
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIWidgetLibrary::SetImageBrush(const FString& WidgetBPPath, const FString& WidgetName, const FString& TexturePath)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UImage* ImageWidget = Cast<UImage>(Widget);
    if (!ImageWidget)
    {
        return UCLI_BOOL_FAIL("Widget %s is not an Image", *WidgetName)
            .Hint("Use AddWidget with WidgetClassName=Image to create an Image widget first");
    }

    UTexture2D* Texture = LoadObject<UTexture2D>(nullptr, *TexturePath);
    if (!Texture)
    {
        return UCLI_BOOL_FAIL("Could not load texture %s", *TexturePath)
            .Hint("Use FindAssets with ClassFilter=Texture2D to find valid texture paths");
    }

    ImageWidget->SetBrushFromTexture(Texture);
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIWidgetLibrary::SetButtonStyle(const FString& WidgetBPPath, const FString& WidgetName, const FString& NormalTint, const FString& HoveredTint, const FString& PressedTint)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UButton* Button = Cast<UButton>(Widget);
    if (!Button)
    {
        return UCLI_BOOL_FAIL("Widget %s is not a Button", *WidgetName)
            .Hint("Use AddWidget with WidgetClassName=Button to create a Button widget first");
    }

    FLinearColor NormalColor, HoveredColor, PressedColor;
    if (!ParseColorString(NormalTint, NormalColor))
    {
        return UCLI_BOOL_FAIL("Invalid normalTint format '%s'", *NormalTint)
            .Hint("Use 'R,G,B,A' format, e.g. '0.2,0.3,0.8,1.0'");
    }
    if (!ParseColorString(HoveredTint, HoveredColor))
    {
        return UCLI_BOOL_FAIL("Invalid hoveredTint format '%s'", *HoveredTint)
            .Hint("Use 'R,G,B,A' format, e.g. '0.3,0.4,0.9,1.0'");
    }
    if (!ParseColorString(PressedTint, PressedColor))
    {
        return UCLI_BOOL_FAIL("Invalid pressedTint format '%s'", *PressedTint)
            .Hint("Use 'R,G,B,A' format, e.g. '0.1,0.2,0.6,1.0'");
    }

    FButtonStyle Style = Button->GetStyle();
    Style.Normal.TintColor = FSlateColor(NormalColor);
    Style.Hovered.TintColor = FSlateColor(HoveredColor);
    Style.Pressed.TintColor = FSlateColor(PressedColor);
    Button->SetStyle(Style);
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLIWidgetLibrary::ListWidgets(const FString& WidgetBPPath)
{
    UWidgetBlueprint* WidgetBP = LoadObject<UWidgetBlueprint>(nullptr, *WidgetBPPath);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }

    TArray<FString> WidgetNames;
    WidgetBP->WidgetTree->ForEachWidget([&](UWidget* Widget)
    {
        if (Widget)
        {
            WidgetNames.Add(Widget->GetName());
        }
    });

    return UCLI_OK(FString::Join(WidgetNames, TEXT(",")));
}

bool UUCLIWidgetLibrary::SetWidgetZOrder(const FString& WidgetBPPath, const FString& WidgetName, int32 ZOrder)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UCanvasPanelSlot* CanvasSlot = Cast<UCanvasPanelSlot>(Widget->Slot);
    if (!CanvasSlot)
    {
        return UCLI_BOOL_FAIL("Widget %s is not in a CanvasPanel", *WidgetName)
            .Hint("SetWidgetZOrder only works for widgets inside a CanvasPanel. Use a CanvasPanel as the parent");
    }

    CanvasSlot->SetZOrder(ZOrder);
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIWidgetLibrary::SetProgressBarPercent(const FString& WidgetBPPath, const FString& WidgetName, float Percent)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UProgressBar* PBar = Cast<UProgressBar>(Widget);
    if (!PBar)
    {
        return UCLI_BOOL_FAIL("Widget %s is not a ProgressBar", *WidgetName)
            .Hint("Use AddWidget with WidgetClassName=ProgressBar to create a ProgressBar widget first");
    }

    PBar->SetPercent(FMath::Clamp(Percent, 0.0f, 1.0f));
    WidgetBP->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

bool UUCLIWidgetLibrary::MoveWidgetToIndex(const FString& WidgetBPPath, const FString& WidgetName, int32 NewIndex)
{
    UWidgetBlueprint* WidgetBP = nullptr;
    UWidget* Widget = FindWidgetInBP(WidgetBPPath, WidgetName, WidgetBP);
    if (!WidgetBP || !WidgetBP->WidgetTree)
    {
        return UCLI_BOOL_FAIL("Could not load widget blueprint %s", *WidgetBPPath)
            .Hint("Use FindAssets with ClassFilter=WidgetBlueprint to find valid widget blueprint paths");
    }
    if (!Widget)
    {
        return UCLI_BOOL_FAIL("Could not find widget %s in %s", *WidgetName, *WidgetBPPath)
            .Hint("Use ListWidgets to see existing widgets in the blueprint");
    }

    UPanelWidget* Parent = Widget->GetParent();
    if (!Parent)
    {
        return UCLI_BOOL_FAIL("Widget %s has no parent panel", *WidgetName)
            .Hint("Only widgets inside a panel (CanvasPanel, VerticalBox, etc.) can be reordered");
    }

    // Remove and re-insert at the new index
    int32 CurrentIndex = Parent->GetChildIndex(Widget);
    if (CurrentIndex == INDEX_NONE)
    {
        return UCLI_BOOL_FAIL("Widget %s not found in its parent's child list", *WidgetName)
            .Hint("Use ListWidgets to verify the widget hierarchy");
    }

    // ShiftChild moves the child to the target index
    Parent->ShiftChild(NewIndex, Widget);
    WidgetBP->MarkPackageDirty();
    FBlueprintEditorUtils::MarkBlueprintAsStructurallyModified(WidgetBP);
    return UCLI_BOOL_OK();
}
