#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIBlueprintLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIBlueprintLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a new Blueprint asset. Returns the asset path on success, empty string on failure. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateBlueprint(const FString& PackagePath, const FString& Name, const FString& ParentClass);

    /** Add a CallFunction node to the EventGraph. Returns the node GUID string. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddCallFunctionNode(const FString& BlueprintPath, const FString& FunctionName, int32 PosX, int32 PosY);

    /** Add an Event node (BeginPlay, Tick, etc.) to the EventGraph. Returns the node GUID string. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddEventNode(const FString& BlueprintPath, const FString& EventName, int32 PosX, int32 PosY);

    /** Add a VariableGet node to the EventGraph. Returns the node GUID string. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddVariableGetNode(const FString& BlueprintPath, const FString& VariableName, int32 PosX, int32 PosY);

    /** Add a VariableSet node to the EventGraph. Returns the node GUID string. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddVariableSetNode(const FString& BlueprintPath, const FString& VariableName, int32 PosX, int32 PosY);

    /** Connect two pins between nodes. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool ConnectPins(const FString& BlueprintPath, const FString& SourceNodeGuid, const FString& SourcePinName, const FString& TargetNodeGuid, const FString& TargetPinName);

    /** Add a variable to a Blueprint. VarType can be: bool, int, float, FString, FVector, FRotator, FTransform. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddVariable(const FString& BlueprintPath, const FString& VarName, const FString& VarType);

    /** Compile a Blueprint. Returns empty string on success, error message on failure. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CompileBlueprint(const FString& BlueprintPath);

    /** Delete a node from the EventGraph by its GUID. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool DeleteNode(const FString& BlueprintPath, const FString& NodeGuid);

    // ---- NEW FUNCTIONS ----

    /** Creates a custom event node in the event graph. Returns the node GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddCustomEvent(const FString& BlueprintPath, const FString& EventName, int32 PosX, int32 PosY);

    /** Adds a Timeline node to the event graph. Returns the node GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddTimeline(const FString& BlueprintPath, const FString& TimelineName, float Length, int32 PosX, int32 PosY);

    /** Creates a Blueprint Interface asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateBlueprintInterface(const FString& PackagePath, const FString& Name);

    /** Implements an interface on a blueprint. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddInterfaceToBlueprint(const FString& BlueprintPath, const FString& InterfacePath);

    /** Adds a macro graph to a blueprint. Returns the graph name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddMacroNode(const FString& BlueprintPath, const FString& MacroName);

    /** Adds a new function graph to the blueprint. Returns the graph name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddFunctionGraph(const FString& BlueprintPath, const FString& FunctionName);

    /** Adds an event dispatcher/delegate variable. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddDelegate(const FString& BlueprintPath, const FString& DelegateName);

    /** Sets the default value of a variable. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetVariableDefaultValue(const FString& BlueprintPath, const FString& VariableName, const FString& DefaultValue);

    /** Sets the category of a variable. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetVariableCategory(const FString& BlueprintPath, const FString& VariableName, const FString& Category);

    /** Sets expose on spawn and read-only flags for a variable. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetVariableExposure(const FString& BlueprintPath, const FString& VariableName, bool bExposeOnSpawn, bool bReadOnly);

    /** Adds a local variable to a function graph. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddLocalVariable(const FString& BlueprintPath, const FString& FunctionName, const FString& VarName, const FString& VarType);

    /** Sets the comment on a node. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetNodeComment(const FString& BlueprintPath, const FString& NodeGuid, const FString& Comment);

    /** Collapses nodes into a new function graph. Returns function name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddCollapseNode(const FString& BlueprintPath, const FString& FunctionName);

    /** Lists all functions in a blueprint. Returns comma-separated list. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListFunctions(const FString& BlueprintPath);

    /** Lists all variables in a blueprint. Returns comma-separated list. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString ListVariables(const FString& BlueprintPath);

    /** Adds a breakpoint to a node. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddBreakpoint(const FString& BlueprintPath, const FString& NodeGuid);

    /** Removes a breakpoint from a node. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveBreakpoint(const FString& BlueprintPath, const FString& NodeGuid);

    /** Changes the parent class of a blueprint. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool ReparentBlueprint(const FString& BlueprintPath, const FString& NewParentClass);

    // ---- P2: Variable Replication & Metadata ----

    /** Sets whether a variable is replicated. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetVariableReplicated(const FString& BlueprintPath, const FString& VariableName, bool bReplicated);

    /** Sets the replication notify function for a variable. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetVariableRepNotify(const FString& BlueprintPath, const FString& VariableName, const FString& OnRepFunctionName);

    /** Sets the tooltip metadata on a variable. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetVariableTooltip(const FString& BlueprintPath, const FString& VariableName, const FString& Tooltip);

    /** Creates a new user-defined enum asset. Returns the asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateUserDefinedEnum(const FString& PackagePath, const FString& Name);

    /** Adds an entry to a user-defined enum. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddEnumEntry(const FString& EnumPath, const FString& EntryName, int32 Value);

    /** Creates a new user-defined struct asset. Returns the asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateUserDefinedStruct(const FString& PackagePath, const FString& Name);

    /** Adds a member to a user-defined struct. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddStructMember(const FString& StructPath, const FString& MemberName, const FString& MemberType);

    /** Sets the EditCondition metadata on a variable. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetVariableEditCondition(const FString& BlueprintPath, const FString& VariableName, const FString& EditConditionExpression);

    /** Adds a component to a Blueprint's Simple Construction Script. AttachToComponent is optional (defaults to root). Returns the component variable name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddBlueprintComponent(const FString& BlueprintPath, const FString& ComponentClass, const FString& ComponentName, const FString& AttachToComponent);

    /** Sets a property on a Blueprint SCS component template. PropertyValue is a JSON string. Returns true on success. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool SetBlueprintComponentProperty(const FString& BlueprintPath, const FString& ComponentName, const FString& PropertyName, const FString& PropertyValue);

    /** Removes a member variable (including delegates/event dispatchers) by name. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool RemoveVariable(const FString& BlueprintPath, const FString& VariableName);

    /** Creates an InputAction asset (Enhanced Input). ValueType: Digital, Axis1D, Axis2D, Axis3D */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateInputAction(const FString& PackagePath, const FString& Name, const FString& ValueType);

    /** Adds a key mapping to an InputMappingContext. Key examples: F, G, SpaceBar, LeftShift, Gamepad_FaceButton_Bottom */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static bool AddInputMapping(const FString& MappingContextPath, const FString& InputActionPath, const FString& Key);

    /** Adds an Enhanced Input Action event node to a Blueprint's event graph. Returns node GUID. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString AddEnhancedInputActionEvent(const FString& BlueprintPath, const FString& InputActionPath, int32 PosX, int32 PosY);

private:
    static UBlueprint* LoadBlueprintAsset(const FString& BlueprintPath);
    static UEdGraph* GetEventGraph(UBlueprint* Blueprint);
    static UEdGraphNode* FindNodeByGuid(UEdGraph* Graph, const FString& GuidString);
    static FEdGraphPinType ResolvePinType(const FString& VarType);
};
