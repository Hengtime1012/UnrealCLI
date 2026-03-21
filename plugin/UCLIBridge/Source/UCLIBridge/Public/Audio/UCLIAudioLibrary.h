#pragma once

#include "CoreMinimal.h"
#include "Kismet/BlueprintFunctionLibrary.h"
#include "UCLIAudioLibrary.generated.h"

UCLASS()
class UCLIBRIDGE_API UUCLIAudioLibrary : public UBlueprintFunctionLibrary
{
    GENERATED_BODY()

public:
    /** Create a new MetaSound Source asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateMetaSoundSource(const FString& PackagePath, const FString& Name);

    /** Create a new Sound Cue asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateSoundCue(const FString& PackagePath, const FString& Name);

    /** Create a new Sound Attenuation asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateSoundAttenuation(const FString& PackagePath, const FString& Name);

    /** Create a new Sound Class asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateSoundClass(const FString& PackagePath, const FString& Name);

    /** Create a new Sound Mix asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateSoundMix(const FString& PackagePath, const FString& Name);

    /** Create a new Sound Concurrency asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateSoundConcurrency(const FString& PackagePath, const FString& Name);

    /** Create a new Reverb Effect asset. Returns asset path. */
    UFUNCTION(BlueprintCallable, Category = "UCLIBridge")
    static FString CreateReverbEffect(const FString& PackagePath, const FString& Name);
};
