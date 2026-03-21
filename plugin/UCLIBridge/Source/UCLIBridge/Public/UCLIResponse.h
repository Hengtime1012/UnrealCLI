// UCLIResponse.h — Structured JSON responses for every UCLIBridge function
//
// Every bridge function returns a JSON envelope so callers (including LLMs)
// can distinguish success from failure and know how to recover.
//
// Success: {"ok": true, "value": "/Game/Anim/AM_Attack.AM_Attack"}
// Failure: {"ok": false, "error": "Could not load skeleton at /Game/Bad/Path",
//           "hint": "Use FindAssets with ClassFilter=Skeleton to find valid paths"}
//
// The "hint" field tells the caller what to try next — this is critical for
// LLM agents that need to self-correct on failure.
//
// USAGE:
//
//   FString-returning functions:
//     return UCLI_OK(Montage->GetPathName());
//     return UCLI_FAIL("Could not load skeleton: %s", *SkeletonPath)
//            .Hint("Use FindAssets with ClassFilter=Skeleton to find valid skeleton paths");
//
//   Bool-returning functions:
//     return UCLI_BOOL_OK();
//     return UCLI_BOOL_FAIL("Section %s already exists in montage", *SectionName)
//            .Hint("Use ListMontageSections to see existing sections");
//
// MIGRATION: Incremental — functions not yet migrated still return raw values.
//            The TypeScript executor detects the JSON envelope and unwraps it.

#pragma once

#include "CoreMinimal.h"
#include "Dom/JsonObject.h"
#include "Serialization/JsonSerializer.h"
#include "Serialization/JsonWriter.h"

// ── Builder for FString responses ────────────────────────────────────

class UCLIStringResponse
{
public:
    // Construct a success response
    static UCLIStringResponse Ok(const FString& Value)
    {
        UCLIStringResponse R;
        R.bOk = true;
        R.ValueOrError = Value;
        return R;
    }

    // Construct a failure response
    static UCLIStringResponse Fail(const FString& Error)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: %s"), *Error);
        UCLIStringResponse R;
        R.bOk = false;
        R.ValueOrError = Error;
        return R;
    }

    // Chain a hint onto a failure response
    UCLIStringResponse& Hint(const FString& InHint)
    {
        HintText = InHint;
        return *this;
    }

    // Implicit conversion to FString — serializes to JSON
    operator FString() const
    {
        TSharedRef<FJsonObject> Json = MakeShared<FJsonObject>();
        Json->SetBoolField(TEXT("ok"), bOk);

        if (bOk)
        {
            Json->SetStringField(TEXT("value"), ValueOrError);
        }
        else
        {
            Json->SetStringField(TEXT("error"), ValueOrError);
            if (!HintText.IsEmpty())
            {
                Json->SetStringField(TEXT("hint"), HintText);
            }
        }

        FString Output;
        TSharedRef<TJsonWriter<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>> Writer =
            TJsonWriterFactory<TCHAR, TCondensedJsonPrintPolicy<TCHAR>>::Create(&Output);
        FJsonSerializer::Serialize(Json, Writer);
        return Output;
    }

private:
    bool bOk = false;
    FString ValueOrError;
    FString HintText;
};

// ── Builder for bool responses ───────────────────────────────────────

class UCLIBoolResponse
{
public:
    static UCLIBoolResponse Ok()
    {
        UCLIBoolResponse R;
        R.bOk = true;
        return R;
    }

    static UCLIBoolResponse Fail(const FString& Error)
    {
        UE_LOG(LogTemp, Error, TEXT("UCLIBridge: %s"), *Error);
        UCLIBoolResponse R;
        R.bOk = false;
        R.ErrorText = Error;
        return R;
    }

    UCLIBoolResponse& Hint(const FString& InHint)
    {
        HintText = InHint;
        return *this;
    }

    // Bool functions still return bool — but they log structured info
    operator bool() const
    {
        // For bool returns, we log the structured error for diagnostics
        // but still return true/false since the C++ signature requires it.
        // The TypeScript side will detect bool failures via the false return.
        if (!bOk && !ErrorText.IsEmpty())
        {
            // Log as JSON so the Remote Control response includes it
            FString HintPart = HintText.IsEmpty() ? TEXT("") :
                FString::Printf(TEXT(", \"hint\": \"%s\""), *HintText);
            UE_LOG(LogTemp, Error, TEXT("{\"ok\":false,\"error\":\"%s\"%s}"),
                *ErrorText, *HintPart);
        }
        return bOk;
    }

private:
    bool bOk = false;
    FString ErrorText;
    FString HintText;
};

// ── Path sanitizer ───────────────────────────────────────────────────

// Strip trailing slashes from package paths to prevent UE's
// "ends with '/', which is invalid for LongPackageNames" error.
inline FString UCLISanitizePath(const FString& Path)
{
    FString Clean = Path;
    while (Clean.Len() > 1 && Clean.EndsWith(TEXT("/")))
    {
        Clean.LeftChopInline(1);
    }
    return Clean;
}

// ── Macros ───────────────────────────────────────────────────────────


// Success: return UCLI_OK(AssetPath);
#define UCLI_OK(Value) UCLIStringResponse::Ok(Value)

// Failure with hint chaining: return UCLI_FAIL("msg %s", *Var).Hint("try X");
#define UCLI_FAIL(Fmt, ...) UCLIStringResponse::Fail(FString::Printf(TEXT(Fmt), ##__VA_ARGS__))

// Bool success
#define UCLI_BOOL_OK() UCLIBoolResponse::Ok()

// Bool failure with hint chaining: return UCLI_BOOL_FAIL("msg").Hint("try X");
#define UCLI_BOOL_FAIL(Fmt, ...) UCLIBoolResponse::Fail(FString::Printf(TEXT(Fmt), ##__VA_ARGS__))

// ── Detection helper (for TypeScript side) ───────────────────────────

class UCLIResponse
{
public:
    // Check if a ReturnValue string is a structured response envelope
    static bool IsStructured(const FString& ReturnValue)
    {
        return ReturnValue.StartsWith(TEXT("{\"ok\":"));
    }
};
