using UnrealBuildTool;

public class UCLIBridge : ModuleRules
{
    public UCLIBridge(ReadOnlyTargetRules Target) : base(Target)
    {
        PCHUsage = ModuleRules.PCHUsageMode.UseExplicitOrSharedPCHs;

        PublicDependencyModuleNames.AddRange(new string[]
        {
            "Core",
            "CoreUObject",
            "Engine",
            "InputCore"
        });

        PrivateDependencyModuleNames.AddRange(new string[]
        {
            "UnrealEd",
            "Kismet",
            "KismetCompiler",
            "BlueprintGraph",
            "MaterialEditor",
            "MovieScene",
            "MovieSceneTracks",
            "LevelSequence",
            "LevelSequenceEditor",
            "AnimGraph",
            "AnimGraphRuntime",
            "Niagara",
            "NiagaraEditor",
            "UMG",
            "UMGEditor",
            "Slate",
            "SlateCore",
            "EditorSubsystem",
            "AssetTools",
            "AssetRegistry",
            "Json",
            "JsonUtilities",
            "LevelEditor",
            "EditorFramework",
            "PoseSearch",
            "PhysicsCore",
            "PhysicsUtilities",
            "AIModule",
            "GameplayTasks",
            "Landscape",
            "LandscapeEditor",
            "ControlRig",
            "SourceControl",
            "Chooser",
            "PoseSearchEditor",
            "EnhancedInput",
            "InputBlueprintNodes",
            "InterchangeCore",
            "InterchangeEngine",
            "DataLayerEditor",
            "Foliage"
        });
    }
}
