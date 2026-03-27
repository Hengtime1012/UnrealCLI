#include "Sequencer/UCLISequencerLibrary.h"

#include "LevelSequence.h"
#include "MovieScene.h"
#include "MovieSceneTrack.h"
#include "MovieSceneSection.h"
#include "Tracks/MovieScene3DTransformTrack.h"
#include "Sections/MovieScene3DTransformSection.h"
#include "Tracks/MovieSceneFloatTrack.h"
#include "Sections/MovieSceneFloatSection.h"
#include "Tracks/MovieSceneBoolTrack.h"
#include "Sections/MovieSceneBoolSection.h"
#include "Channels/MovieSceneFloatChannel.h"
#include "Channels/MovieSceneChannelProxy.h"
#include "Tracks/MovieSceneCameraCutTrack.h"
#include "Sections/MovieSceneCameraCutSection.h"
#include "Tracks/MovieSceneAudioTrack.h"
#include "Sections/MovieSceneAudioSection.h"
#include "Tracks/MovieSceneEventTrack.h"
#include "Tracks/MovieSceneSubTrack.h"
#include "Sections/MovieSceneSubSection.h"
#include "Tracks/MovieSceneFadeTrack.h"
#include "Sections/MovieSceneFadeSection.h"
#include "Tracks/MovieSceneVisibilityTrack.h"
#include "Sections/MovieSceneBoolSection.h"
#include "MovieSceneBindingReferences.h"
#include "Sound/SoundBase.h"
#include "Camera/CameraActor.h"
#include "AssetRegistry/AssetRegistryModule.h"
#include "AssetToolsModule.h"
#include "IAssetTools.h"
#include "UObject/SavePackage.h"
#include "Engine/World.h"
#include "EngineUtils.h"
#include "Misc/FrameRate.h"
#include "Serialization/JsonReader.h"
#include "Serialization/JsonSerializer.h"
#include "Dom/JsonObject.h"
#include "UCLIResponse.h"

// Suppress deprecation warnings for UMovieScene::GetBindings() non-const overload
// We only use const references, but the compiler still resolves to the deprecated non-const overload.
// Also suppresses Binding.GetName() deprecation (we use FindPossessable/FindSpawnable instead where needed).
PRAGMA_DISABLE_DEPRECATION_WARNINGS

static ULevelSequence* LoadSequenceAsset(const FString& SequencePath)
{
    return LoadObject<ULevelSequence>(nullptr, *SequencePath);
}

FString UUCLISequencerLibrary::CreateLevelSequence(const FString& PackagePath, const FString& Name)
{
    FString FullPath = UCLISanitizePath(PackagePath) / Name;
    UPackage* Package = CreatePackage(*FullPath);
    if (!Package)
    {
        return UCLI_FAIL("Failed to create package %s", *FullPath)
            .Hint("Ensure the PackagePath starts with /Game/ and contains no invalid characters");
    }

    ULevelSequence* NewSequence = NewObject<ULevelSequence>(Package, FName(*Name), RF_Public | RF_Standalone);
    if (NewSequence)
    {
        NewSequence->Initialize();
    }

    if (!NewSequence)
    {
        return UCLI_FAIL("Failed to create level sequence %s", *Name)
            .Hint("Ensure the name contains no invalid characters or spaces");
    }

    FAssetRegistryModule::AssetCreated(NewSequence);
    NewSequence->MarkPackageDirty();

    FString PackageFileName = FPackageName::LongPackageNameToFilename(FullPath, FPackageName::GetAssetPackageExtension());
    FSavePackageArgs SaveArgs;
    SaveArgs.TopLevelFlags = EObjectFlags::RF_Public | EObjectFlags::RF_Standalone;
    UPackage::SavePackage(Package, NewSequence, *PackageFileName, SaveArgs);

    return UCLI_OK(NewSequence->GetPathName());
}

FString UUCLISequencerLibrary::AddBindingTrack(const FString& SequencePath, const FString& ActorPath)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    // Find the actor in the world
    AActor* TargetActor = nullptr;
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (World)
    {
        for (TActorIterator<AActor> It(World); It; ++It)
        {
            if (It->GetPathName() == ActorPath || It->GetActorLabel() == ActorPath || It->GetName() == ActorPath)
            {
                TargetActor = *It;
                break;
            }
        }
    }

    // Create a possessable binding
    FGuid BindingGuid = MovieScene->AddPossessable(
        TargetActor ? TargetActor->GetActorLabel() : FPaths::GetBaseFilename(ActorPath),
        TargetActor ? TargetActor->GetClass() : AActor::StaticClass()
    );

    if (TargetActor)
    {
        Sequence->BindPossessableObject(BindingGuid, *TargetActor, TargetActor->GetWorld());
    }

    Sequence->MarkPackageDirty();

    return UCLI_OK(BindingGuid.ToString());
}

FString UUCLISequencerLibrary::AddTransformSection(const FString& SequencePath, const FString& BindingGuid)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    FGuid Guid;
    FGuid::Parse(BindingGuid, Guid);

    // Find the binding
    if (!MovieScene->FindPossessable(Guid) && !MovieScene->FindSpawnable(Guid))
    {
        return UCLI_FAIL("Could not find binding %s in sequence", *BindingGuid)
            .Hint("Use ListBindings to see existing bindings in the sequence");
    }

    UMovieScene3DTransformTrack* TransformTrack = MovieScene->AddTrack<UMovieScene3DTransformTrack>(Guid);
    if (!TransformTrack)
    {
        return UCLI_FAIL("Failed to add transform track to binding %s", *BindingGuid)
            .Hint("A transform track may already exist on this binding. Use ListBindings to check");
    }

    UMovieSceneSection* Section = TransformTrack->CreateNewSection();
    if (Section)
    {
        Section->SetRange(TRange<FFrameNumber>(FFrameNumber(0), FFrameNumber(MovieScene->GetTickResolution().AsFrameNumber(10.0f))));
        TransformTrack->AddSection(*Section);
    }

    Sequence->MarkPackageDirty();

    return UCLI_OK(TransformTrack->GetSignature().ToString());
}

FString UUCLISequencerLibrary::AddPropertyTrack(const FString& SequencePath, const FString& BindingGuid, const FString& PropertyPath)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    FGuid Guid;
    FGuid::Parse(BindingGuid, Guid);

    UMovieSceneFloatTrack* FloatTrack = MovieScene->AddTrack<UMovieSceneFloatTrack>(Guid);
    if (!FloatTrack)
    {
        return UCLI_FAIL("Failed to add float track for property %s", *PropertyPath)
            .Hint("Use ListBindings to verify the binding GUID is valid");
    }

    FloatTrack->SetPropertyNameAndPath(FName(*FPaths::GetBaseFilename(PropertyPath)), PropertyPath);

    UMovieSceneSection* Section = FloatTrack->CreateNewSection();
    if (Section)
    {
        Section->SetRange(TRange<FFrameNumber>(FFrameNumber(0), FFrameNumber(MovieScene->GetTickResolution().AsFrameNumber(10.0f))));
        FloatTrack->AddSection(*Section);
    }

    Sequence->MarkPackageDirty();

    return UCLI_OK(FloatTrack->GetSignature().ToString());
}

bool UUCLISequencerLibrary::AddKeyframe(const FString& SequencePath, const FString& TrackGuid, float TimeInSeconds, const FString& ValueJson)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_BOOL_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_BOOL_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    // Parse ValueJson
    TSharedPtr<FJsonObject> JsonObject;
    TSharedRef<TJsonReader<>> Reader = TJsonReaderFactory<>::Create(ValueJson);
    if (!FJsonSerializer::Deserialize(Reader, JsonObject) || !JsonObject.IsValid())
    {
        // Try treating as a simple float value
        float FloatValue = FCString::Atof(*ValueJson);

        // Find the track by GUID
        FGuid Guid;
        FGuid::Parse(TrackGuid, Guid);

        FFrameRate TickResolution = MovieScene->GetTickResolution();
        FFrameNumber FrameNumber = TickResolution.AsFrameNumber(TimeInSeconds);

        // Search all bindings for the track
        for (const FMovieSceneBinding& Binding : MovieScene->GetBindings())
        {
            for (UMovieSceneTrack* Track : Binding.GetTracks())
            {
                if (Track && Track->GetSignature().ToString() == TrackGuid)
                {
                    for (UMovieSceneSection* Section : Track->GetAllSections())
                    {
                        FMovieSceneChannelProxy& ChannelProxy = Section->GetChannelProxy();
                        TArrayView<FMovieSceneFloatChannel*> FloatChannels = ChannelProxy.GetChannels<FMovieSceneFloatChannel>();
                        if (FloatChannels.Num() > 0)
                        {
                            FloatChannels[0]->AddCubicKey(FrameNumber, FloatValue);
                            Section->ExpandToFrame(FrameNumber);
                            Sequence->MarkPackageDirty();
                            return UCLI_BOOL_OK();
                        }
                    }
                }
            }
        }

        return UCLI_BOOL_FAIL("Could not find track %s or no float channel available", *TrackGuid)
            .Hint("Track GUIDs are returned by AddBindingTrack and AddTransformSection. TimeInSeconds is a float, e.g. 0.0, 1.5, 2.0");
    }

    // JSON object provided - handle structured keyframe data
    FGuid Guid;
    FGuid::Parse(TrackGuid, Guid);

    FFrameRate TickResolution = MovieScene->GetTickResolution();
    FFrameNumber FrameNumber = TickResolution.AsFrameNumber(TimeInSeconds);

    for (const FMovieSceneBinding& Binding : MovieScene->GetBindings())
    {
        for (UMovieSceneTrack* Track : Binding.GetTracks())
        {
            if (Track && Track->GetSignature().ToString() == TrackGuid)
            {
                for (UMovieSceneSection* Section : Track->GetAllSections())
                {
                    FMovieSceneChannelProxy& ChannelProxy = Section->GetChannelProxy();
                    TArrayView<FMovieSceneFloatChannel*> FloatChannels = ChannelProxy.GetChannels<FMovieSceneFloatChannel>();

                    // For transform tracks: channels are LocationX, LocationY, LocationZ, RotationX, RotationY, RotationZ, ScaleX, ScaleY, ScaleZ
                    double Value = 0.0;
                    if (JsonObject->TryGetNumberField(TEXT("LocationX"), Value) && FloatChannels.Num() > 0)
                        FloatChannels[0]->AddCubicKey(FrameNumber, Value);
                    if (JsonObject->TryGetNumberField(TEXT("LocationY"), Value) && FloatChannels.Num() > 1)
                        FloatChannels[1]->AddCubicKey(FrameNumber, Value);
                    if (JsonObject->TryGetNumberField(TEXT("LocationZ"), Value) && FloatChannels.Num() > 2)
                        FloatChannels[2]->AddCubicKey(FrameNumber, Value);
                    if (JsonObject->TryGetNumberField(TEXT("RotationX"), Value) && FloatChannels.Num() > 3)
                        FloatChannels[3]->AddCubicKey(FrameNumber, Value);
                    if (JsonObject->TryGetNumberField(TEXT("RotationY"), Value) && FloatChannels.Num() > 4)
                        FloatChannels[4]->AddCubicKey(FrameNumber, Value);
                    if (JsonObject->TryGetNumberField(TEXT("RotationZ"), Value) && FloatChannels.Num() > 5)
                        FloatChannels[5]->AddCubicKey(FrameNumber, Value);
                    if (JsonObject->TryGetNumberField(TEXT("ScaleX"), Value) && FloatChannels.Num() > 6)
                        FloatChannels[6]->AddCubicKey(FrameNumber, Value);
                    if (JsonObject->TryGetNumberField(TEXT("ScaleY"), Value) && FloatChannels.Num() > 7)
                        FloatChannels[7]->AddCubicKey(FrameNumber, Value);
                    if (JsonObject->TryGetNumberField(TEXT("ScaleZ"), Value) && FloatChannels.Num() > 8)
                        FloatChannels[8]->AddCubicKey(FrameNumber, Value);

                    // Also handle simple "Value" key
                    if (JsonObject->TryGetNumberField(TEXT("Value"), Value) && FloatChannels.Num() > 0)
                        FloatChannels[0]->AddCubicKey(FrameNumber, Value);

                    Section->ExpandToFrame(FrameNumber);
                    Sequence->MarkPackageDirty();
                    return UCLI_BOOL_OK();
                }
            }
        }
    }

    return UCLI_BOOL_FAIL("Could not find track %s in sequence", *TrackGuid)
        .Hint("Track GUIDs are returned by AddBindingTrack and AddTransformSection. ValueJson for transform keyframes: {\"Location\":{\"X\":0,\"Y\":0,\"Z\":0},\"Rotation\":{\"Pitch\":0,\"Yaw\":0,\"Roll\":0}}");
}

bool UUCLISequencerLibrary::SetPlaybackRange(const FString& SequencePath, float StartSeconds, float EndSeconds)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_BOOL_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_BOOL_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    FFrameRate TickResolution = MovieScene->GetTickResolution();
    FFrameNumber StartFrame = TickResolution.AsFrameNumber(StartSeconds);
    FFrameNumber EndFrame = TickResolution.AsFrameNumber(EndSeconds);

    MovieScene->SetPlaybackRange(TRange<FFrameNumber>(StartFrame, EndFrame));

    Sequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLISequencerLibrary::AddCameraCutTrack(const FString& SequencePath)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    UMovieSceneCameraCutTrack* CameraCutTrack = MovieScene->AddTrack<UMovieSceneCameraCutTrack>();
    if (!CameraCutTrack)
    {
        return UCLI_FAIL("Failed to add camera cut track to sequence %s", *SequencePath)
            .Hint("A camera cut track may already exist. Only one camera cut track is allowed per sequence");
    }

    Sequence->MarkPackageDirty();
    return UCLI_OK(CameraCutTrack->GetSignature().ToString());
}

bool UUCLISequencerLibrary::AddCameraCutSection(const FString& SequencePath, const FString& CameraActorPath, float StartSeconds, float EndSeconds)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_BOOL_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_BOOL_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    // Find the camera cut track
    UMovieSceneCameraCutTrack* CameraCutTrack = MovieScene->FindTrack<UMovieSceneCameraCutTrack>();
    if (!CameraCutTrack)
    {
        CameraCutTrack = MovieScene->AddTrack<UMovieSceneCameraCutTrack>();
        if (!CameraCutTrack)
        {
            return UCLI_BOOL_FAIL("Failed to create camera cut track in sequence %s", *SequencePath)
                .Hint("Try calling AddCameraCutTrack first to create the track explicitly");
        }
    }

    // Find or create binding for camera actor
    AActor* CameraActor = nullptr;
    UWorld* World = GEditor ? GEditor->GetEditorWorldContext().World() : nullptr;
    if (World)
    {
        for (TActorIterator<ACameraActor> It(World); It; ++It)
        {
            if (It->GetPathName() == CameraActorPath || It->GetActorLabel() == CameraActorPath || It->GetName() == CameraActorPath)
            {
                CameraActor = *It;
                break;
            }
        }
    }

    // Create a possessable binding for the camera if we found it
    FGuid CameraGuid;
    if (CameraActor)
    {
        // Check if already bound
        for (const FMovieSceneBinding& Binding : MovieScene->GetBindings())
        {
            TArray<UObject*, TInlineAllocator<1>> BoundObjects;
            Sequence->LocateBoundObjects(Binding.GetObjectGuid(), nullptr, BoundObjects);
            for (UObject* Obj : BoundObjects)
            {
                if (Obj == CameraActor)
                {
                    CameraGuid = Binding.GetObjectGuid();
                    break;
                }
            }
            if (CameraGuid.IsValid()) break;
        }

        if (!CameraGuid.IsValid())
        {
            CameraGuid = MovieScene->AddPossessable(CameraActor->GetActorLabel(), CameraActor->GetClass());
            Sequence->BindPossessableObject(CameraGuid, *CameraActor, CameraActor->GetWorld());
        }
    }

    FFrameRate TickResolution = MovieScene->GetTickResolution();
    FFrameNumber StartFrame = TickResolution.AsFrameNumber(StartSeconds);
    FFrameNumber EndFrame = TickResolution.AsFrameNumber(EndSeconds);

    UMovieSceneSection* Section = CameraCutTrack->CreateNewSection();
    if (UMovieSceneCameraCutSection* CutSection = Cast<UMovieSceneCameraCutSection>(Section))
    {
        CutSection->SetRange(TRange<FFrameNumber>(StartFrame, EndFrame));
        if (CameraGuid.IsValid())
        {
            CutSection->SetCameraBindingID(UE::MovieScene::FRelativeObjectBindingID(CameraGuid));
        }
        CameraCutTrack->AddSection(*CutSection);
    }

    Sequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLISequencerLibrary::AddAudioTrack(const FString& SequencePath, const FString& SoundAssetPath)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    USoundBase* Sound = LoadObject<USoundBase>(nullptr, *SoundAssetPath);
    if (!Sound)
    {
        return UCLI_FAIL("Could not load sound asset %s", *SoundAssetPath)
            .Hint("Use FindAssets with ClassFilter=SoundWave or ClassFilter=SoundCue to find valid sound paths");
    }

    UMovieSceneAudioTrack* AudioTrack = MovieScene->AddTrack<UMovieSceneAudioTrack>();
    if (!AudioTrack)
    {
        return UCLI_FAIL("Failed to add audio track to sequence %s", *SequencePath)
            .Hint("Check if the sequence already has the maximum number of audio tracks");
    }

    AudioTrack->AddNewSoundOnRow(Sound, FFrameNumber(0), 0);

    Sequence->MarkPackageDirty();
    return UCLI_OK(AudioTrack->GetSignature().ToString());
}

FString UUCLISequencerLibrary::AddEventTrack(const FString& SequencePath, const FString& BindingGuid)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    FGuid Guid;
    FGuid::Parse(BindingGuid, Guid);

    UMovieSceneEventTrack* EventTrack = MovieScene->AddTrack<UMovieSceneEventTrack>(Guid);
    if (!EventTrack)
    {
        return UCLI_FAIL("Failed to add event track to binding %s", *BindingGuid)
            .Hint("Use ListBindings to see existing bindings in the sequence");
    }

    UMovieSceneSection* Section = EventTrack->CreateNewSection();
    if (Section)
    {
        Section->SetRange(TRange<FFrameNumber>(FFrameNumber(0), FFrameNumber(MovieScene->GetTickResolution().AsFrameNumber(10.0f))));
        EventTrack->AddSection(*Section);
    }

    Sequence->MarkPackageDirty();
    return UCLI_OK(EventTrack->GetSignature().ToString());
}

bool UUCLISequencerLibrary::AddSubSequence(const FString& SequencePath, const FString& SubSequencePath, float StartSeconds, float EndSeconds)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_BOOL_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    ULevelSequence* SubSequence = LoadObject<ULevelSequence>(nullptr, *SubSequencePath);
    if (!SubSequence)
    {
        return UCLI_BOOL_FAIL("Could not load sub-sequence %s", *SubSequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_BOOL_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    UMovieSceneSubTrack* SubTrack = MovieScene->AddTrack<UMovieSceneSubTrack>();
    if (!SubTrack)
    {
        return UCLI_BOOL_FAIL("Failed to add sub track to sequence %s", *SequencePath)
            .Hint("Check if the sequence supports sub-tracks");
    }

    FFrameRate TickResolution = MovieScene->GetTickResolution();
    FFrameNumber StartFrame = TickResolution.AsFrameNumber(StartSeconds);
    FFrameNumber EndFrame = TickResolution.AsFrameNumber(EndSeconds);

    UMovieSceneSubSection* SubSection = SubTrack->AddSequence(SubSequence, StartFrame, (EndFrame - StartFrame).Value);
    if (!SubSection)
    {
        return UCLI_BOOL_FAIL("Failed to add sub-sequence section for %s", *SubSequencePath)
            .Hint("Ensure StartSeconds < EndSeconds and both are non-negative. TimeInSeconds is a float, e.g. 0.0, 1.5, 2.0");
    }

    Sequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLISequencerLibrary::AddFadeTrack(const FString& SequencePath)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    UMovieSceneFadeTrack* FadeTrack = MovieScene->AddTrack<UMovieSceneFadeTrack>();
    if (!FadeTrack)
    {
        return UCLI_FAIL("Failed to add fade track to sequence %s", *SequencePath)
            .Hint("A fade track may already exist. Only one fade track is allowed per sequence");
    }

    UMovieSceneSection* Section = FadeTrack->CreateNewSection();
    if (Section)
    {
        Section->SetRange(TRange<FFrameNumber>(FFrameNumber(0), FFrameNumber(MovieScene->GetTickResolution().AsFrameNumber(10.0f))));
        FadeTrack->AddSection(*Section);
    }

    Sequence->MarkPackageDirty();
    return UCLI_OK(FadeTrack->GetSignature().ToString());
}

bool UUCLISequencerLibrary::SetSequenceFrameRate(const FString& SequencePath, int32 Numerator, int32 Denominator)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_BOOL_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_BOOL_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    MovieScene->SetDisplayRate(FFrameRate(Numerator, Denominator));

    Sequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLISequencerLibrary::AddVisibilityTrack(const FString& SequencePath, const FString& BindingGuid)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    FGuid Guid;
    FGuid::Parse(BindingGuid, Guid);

    UMovieSceneVisibilityTrack* VisTrack = MovieScene->AddTrack<UMovieSceneVisibilityTrack>(Guid);
    if (!VisTrack)
    {
        return UCLI_FAIL("Failed to add visibility track to binding %s", *BindingGuid)
            .Hint("Use ListBindings to see existing bindings in the sequence");
    }

    UMovieSceneSection* Section = VisTrack->CreateNewSection();
    if (Section)
    {
        Section->SetRange(TRange<FFrameNumber>(FFrameNumber(0), FFrameNumber(MovieScene->GetTickResolution().AsFrameNumber(10.0f))));
        VisTrack->AddSection(*Section);
    }

    Sequence->MarkPackageDirty();
    return UCLI_OK(VisTrack->GetSignature().ToString());
}

FString UUCLISequencerLibrary::ListBindings(const FString& SequencePath)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    TArray<FString> Entries;

    // Possessables
    for (int32 i = 0; i < MovieScene->GetPossessableCount(); ++i)
    {
        const FMovieScenePossessable& Possessable = MovieScene->GetPossessable(i);
        Entries.Add(Possessable.GetGuid().ToString() + TEXT(":") + Possessable.GetName());
    }

    // Spawnables
    for (int32 i = 0; i < MovieScene->GetSpawnableCount(); ++i)
    {
        const FMovieSceneSpawnable& Spawnable = MovieScene->GetSpawnable(i);
        Entries.Add(Spawnable.GetGuid().ToString() + TEXT(":") + Spawnable.GetName());
    }

    return UCLI_OK(FString::Join(Entries, TEXT(",")));
}

bool UUCLISequencerLibrary::RemoveTrack(const FString& SequencePath, const FString& TrackGuid)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_BOOL_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_BOOL_FAIL("No MovieScene in sequence %s", *SequencePath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    // Search all bindings for the track
    for (const FMovieSceneBinding& Binding : MovieScene->GetBindings())
    {
        for (UMovieSceneTrack* Track : Binding.GetTracks())
        {
            if (Track && Track->GetSignature().ToString() == TrackGuid)
            {
                MovieScene->RemoveTrack(*Track);
                Sequence->MarkPackageDirty();
                return UCLI_BOOL_OK();
            }
        }
    }

    // Also search master tracks
    for (UMovieSceneTrack* Track : MovieScene->GetTracks())
    {
        if (Track && Track->GetSignature().ToString() == TrackGuid)
        {
            MovieScene->RemoveTrack(*Track);
            Sequence->MarkPackageDirty();
            return UCLI_BOOL_OK();
        }
    }

    return UCLI_BOOL_FAIL("Could not find track with GUID %s in sequence", *TrackGuid)
        .Hint("Track GUIDs are returned by AddBindingTrack and AddTransformSection. Use ListBindings to see existing bindings");
}

// ---- P2: Sequencer Key Interpolation ----

// Helper to find a track by its signature GUID string across all bindings and master tracks
static UMovieSceneTrack* FindTrackByGuid(UMovieScene* MovieScene, const FString& TrackGuid)
{
    if (!MovieScene) return nullptr;

    for (const FMovieSceneBinding& Binding : MovieScene->GetBindings())
    {
        for (UMovieSceneTrack* Track : Binding.GetTracks())
        {
            if (Track && Track->GetSignature().ToString() == TrackGuid)
            {
                return Track;
            }
        }
    }

    for (UMovieSceneTrack* Track : MovieScene->GetTracks())
    {
        if (Track && Track->GetSignature().ToString() == TrackGuid)
        {
            return Track;
        }
    }

    return nullptr;
}

// Helper to get the first float channel from the first section of a track
static FMovieSceneFloatChannel* GetFirstFloatChannel(UMovieSceneTrack* Track)
{
    if (!Track) return nullptr;

    for (UMovieSceneSection* Section : Track->GetAllSections())
    {
        if (!Section) continue;
        FMovieSceneChannelProxy& ChannelProxy = Section->GetChannelProxy();
        TArrayView<FMovieSceneFloatChannel*> FloatChannels = ChannelProxy.GetChannels<FMovieSceneFloatChannel>();
        if (FloatChannels.Num() > 0)
        {
            return FloatChannels[0];
        }
    }
    return nullptr;
}

static ERichCurveInterpMode ParseInterpMode(const FString& Interpolation)
{
    if (Interpolation.Equals(TEXT("Linear"), ESearchCase::IgnoreCase))
    {
        return RCIM_Linear;
    }
    else if (Interpolation.Equals(TEXT("Cubic"), ESearchCase::IgnoreCase))
    {
        return RCIM_Cubic;
    }
    else if (Interpolation.Equals(TEXT("Constant"), ESearchCase::IgnoreCase))
    {
        return RCIM_Constant;
    }
    else
    {
        // Default to cubic for "Auto" and unknown
        return RCIM_Cubic;
    }
}

static FString InterpModeToString(ERichCurveInterpMode Mode)
{
    switch (Mode)
    {
    case RCIM_Linear: return TEXT("Linear");
    case RCIM_Cubic: return TEXT("Cubic");
    case RCIM_Constant: return TEXT("Constant");
    default: return TEXT("Unknown");
    }
}

bool UUCLISequencerLibrary::SetKeyInterpolation(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex, const FString& Interpolation)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_BOOL_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    UMovieSceneTrack* Track = FindTrackByGuid(MovieScene, TrackGuid);
    if (!Track)
    {
        return UCLI_BOOL_FAIL("Could not find track %s in sequence", *TrackGuid)
            .Hint("Track GUIDs are returned by AddBindingTrack and AddTransformSection");
    }

    FMovieSceneFloatChannel* Channel = GetFirstFloatChannel(Track);
    if (!Channel)
    {
        return UCLI_BOOL_FAIL("No float channel found on track %s", *TrackGuid)
            .Hint("This track type may not have float channels. Transform and property tracks have float channels");
    }

    TArrayView<FMovieSceneFloatValue> Values = Channel->GetData().GetValues();
    if (KeyIndex < 0 || KeyIndex >= Values.Num())
    {
        return UCLI_BOOL_FAIL("Key index %d out of range (track has %d keys)", KeyIndex, Values.Num())
            .Hint("Use GetKeyCount to find the valid key index range (0 to count-1)");
    }

    Values[KeyIndex].InterpMode = ParseInterpMode(Interpolation);

    Channel->AutoSetTangents();
    Sequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

FString UUCLISequencerLibrary::GetKeyInterpolation(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    UMovieSceneTrack* Track = FindTrackByGuid(MovieScene, TrackGuid);
    if (!Track)
    {
        return UCLI_FAIL("Could not find track %s in sequence", *TrackGuid)
            .Hint("Track GUIDs are returned by AddBindingTrack and AddTransformSection");
    }

    FMovieSceneFloatChannel* Channel = GetFirstFloatChannel(Track);
    if (!Channel)
    {
        return UCLI_FAIL("No float channel found on track %s", *TrackGuid)
            .Hint("This track type may not have float channels. Transform and property tracks have float channels");
    }

    TArrayView<const FMovieSceneFloatValue> Values = Channel->GetData().GetValues();
    if (KeyIndex < 0 || KeyIndex >= Values.Num())
    {
        return UCLI_FAIL("Key index %d out of range (track has %d keys)", KeyIndex, Values.Num())
            .Hint("Use GetKeyCount to find the valid key index range (0 to count-1)");
    }

    return UCLI_OK(InterpModeToString(Values[KeyIndex].InterpMode));
}

bool UUCLISequencerLibrary::SetKeyTangent(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex, float ArriveTangent, float LeaveTangent)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_BOOL_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    UMovieSceneTrack* Track = FindTrackByGuid(MovieScene, TrackGuid);
    if (!Track)
    {
        return UCLI_BOOL_FAIL("Could not find track %s in sequence", *TrackGuid)
            .Hint("Track GUIDs are returned by AddBindingTrack and AddTransformSection");
    }

    FMovieSceneFloatChannel* Channel = GetFirstFloatChannel(Track);
    if (!Channel)
    {
        return UCLI_BOOL_FAIL("No float channel found on track %s", *TrackGuid)
            .Hint("This track type may not have float channels. Transform and property tracks have float channels");
    }

    TArrayView<FMovieSceneFloatValue> Values = Channel->GetData().GetValues();
    if (KeyIndex < 0 || KeyIndex >= Values.Num())
    {
        return UCLI_BOOL_FAIL("Key index %d out of range (track has %d keys)", KeyIndex, Values.Num())
            .Hint("Use GetKeyCount to find the valid key index range (0 to count-1)");
    }

    Values[KeyIndex].Tangent.ArriveTangent = ArriveTangent;
    Values[KeyIndex].Tangent.LeaveTangent = LeaveTangent;
    Values[KeyIndex].TangentMode = RCTM_User;

    Sequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

int32 UUCLISequencerLibrary::GetKeyCount(const FString& SequencePath, const FString& TrackGuid)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Could not load sequence %s"), *SequencePath);
        return -1;
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    UMovieSceneTrack* Track = FindTrackByGuid(MovieScene, TrackGuid);
    if (!Track)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Could not find track %s"), *TrackGuid);
        return -1;
    }

    FMovieSceneFloatChannel* Channel = GetFirstFloatChannel(Track);
    if (!Channel)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: No float channel found on track %s"), *TrackGuid);
        return -1;
    }

    return Channel->GetData().GetValues().Num();
}

float UUCLISequencerLibrary::GetKeyTime(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Could not load sequence %s"), *SequencePath);
        return -1.0f;
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    UMovieSceneTrack* Track = FindTrackByGuid(MovieScene, TrackGuid);
    if (!Track)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Could not find track %s"), *TrackGuid);
        return -1.0f;
    }

    FMovieSceneFloatChannel* Channel = GetFirstFloatChannel(Track);
    if (!Channel)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: No float channel found on track %s"), *TrackGuid);
        return -1.0f;
    }

    TArrayView<const FFrameNumber> Times = Channel->GetData().GetTimes();
    if (KeyIndex < 0 || KeyIndex >= Times.Num())
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: Key index %d out of range (count: %d)"), KeyIndex, Times.Num());
        return -1.0f;
    }

    FFrameRate TickResolution = MovieScene->GetTickResolution();
    return TickResolution.AsSeconds(Times[KeyIndex]);
}

bool UUCLISequencerLibrary::SetKeyTime(const FString& SequencePath, const FString& TrackGuid, int32 KeyIndex, float NewTime)
{
    ULevelSequence* Sequence = LoadSequenceAsset(SequencePath);
    if (!Sequence)
    {
        return UCLI_BOOL_FAIL("Could not load sequence %s", *SequencePath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    UMovieSceneTrack* Track = FindTrackByGuid(MovieScene, TrackGuid);
    if (!Track)
    {
        return UCLI_BOOL_FAIL("Could not find track %s in sequence", *TrackGuid)
            .Hint("Track GUIDs are returned by AddBindingTrack and AddTransformSection");
    }

    FMovieSceneFloatChannel* Channel = GetFirstFloatChannel(Track);
    if (!Channel)
    {
        return UCLI_BOOL_FAIL("No float channel found on track %s", *TrackGuid)
            .Hint("This track type may not have float channels. Transform and property tracks have float channels");
    }

    TArrayView<const FFrameNumber> Times = Channel->GetData().GetTimes();
    if (KeyIndex < 0 || KeyIndex >= Times.Num())
    {
        return UCLI_BOOL_FAIL("Key index %d out of range (track has %d keys)", KeyIndex, Times.Num())
            .Hint("Use GetKeyCount to find the valid key index range (0 to count-1)");
    }

    FFrameRate TickResolution = MovieScene->GetTickResolution();
    FFrameNumber NewFrame = TickResolution.AsFrameNumber(NewTime);

    // Get the value at the current key
    TArrayView<const FMovieSceneFloatValue> Values = Channel->GetData().GetValues();
    FMovieSceneFloatValue KeyValue = Values[KeyIndex];

    // Remove old key and add at new time
    Channel->GetData().RemoveKey(KeyIndex);
    Channel->AddCubicKey(NewFrame, KeyValue.Value);

    Sequence->MarkPackageDirty();
    return UCLI_BOOL_OK();
}

// ---- P3: Sequencer Track Management ----

FString UUCLISequencerLibrary::ListSequenceTracks(const FString& SequencePath)
{
    FString SanitizedPath = UCLISanitizePath(SequencePath);
    ULevelSequence* Sequence = LoadSequenceAsset(SanitizedPath);
    if (!Sequence)
    {
        return UCLI_FAIL("Could not load sequence %s", *SanitizedPath)
            .Hint("Use FindAssets with ClassFilter=LevelSequence to find valid sequence paths");
    }

    UMovieScene* MovieScene = Sequence->GetMovieScene();
    if (!MovieScene)
    {
        return UCLI_FAIL("No MovieScene in sequence %s", *SanitizedPath)
            .Hint("The sequence may be corrupted. Try creating a new one with CreateLevelSequence");
    }

    TArray<TSharedPtr<FJsonValue>> TracksArray;

    // Helper lambda to add a track entry to the array
    auto AddTrackEntry = [&TracksArray](UMovieSceneTrack* Track, const FString& BindingName)
    {
        if (!Track) return;

        TSharedPtr<FJsonObject> TrackObj = MakeShared<FJsonObject>();
        TrackObj->SetStringField(TEXT("name"), Track->GetTrackName().ToString());
        TrackObj->SetStringField(TEXT("type"), Track->GetClass()->GetName());
        TrackObj->SetStringField(TEXT("guid"), Track->GetSignature().ToString());
        if (!BindingName.IsEmpty())
        {
            TrackObj->SetStringField(TEXT("binding"), BindingName);
        }
        TracksArray.Add(MakeShared<FJsonValueObject>(TrackObj));
    };

    // Master tracks (not bound to any object)
    for (UMovieSceneTrack* Track : MovieScene->GetTracks())
    {
        AddTrackEntry(Track, TEXT(""));
    }

    // Binding tracks (bound to possessables/spawnables)
    for (const FMovieSceneBinding& Binding : MovieScene->GetBindings())
    {
        // Get binding name from possessable/spawnable (Binding.GetName() is deprecated in UE 5.7)
        FString BindingName;
        if (const FMovieScenePossessable* Poss = MovieScene->FindPossessable(Binding.GetObjectGuid()))
        {
            BindingName = Poss->GetName();
        }
        else if (const FMovieSceneSpawnable* Spawn = MovieScene->FindSpawnable(Binding.GetObjectGuid()))
        {
            BindingName = Spawn->GetName();
        }
        for (UMovieSceneTrack* Track : Binding.GetTracks())
        {
            AddTrackEntry(Track, BindingName);
        }
    }

    // Serialize to JSON string
    FString Output;
    TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
        TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);

    FJsonSerializer::Serialize(TracksArray, Writer);

    return UCLI_OK(Output);
}

bool UUCLISequencerLibrary::SetTrackDisplayName(const FString& SequencePath, const FString& TrackGuid, const FString& DisplayName)
{
    // UMovieSceneTrack::SetDisplayName was removed in UE 5.7.
    // Track display names are now managed by the editor UI and are not settable programmatically.
    return UCLI_BOOL_FAIL("SetTrackDisplayName is not supported in UE 5.7")
        .Hint("UMovieSceneTrack::SetDisplayName was removed. Track names are derived from their type and binding automatically");
}

PRAGMA_ENABLE_DEPRECATION_WARNINGS
