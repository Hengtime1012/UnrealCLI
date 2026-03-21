#include "SourceControl/UCLISourceControlLibrary.h"

#include "ISourceControlModule.h"
#include "ISourceControlProvider.h"
#include "SourceControlOperations.h"
#include "SourceControlHelpers.h"
#include "UCLIResponse.h"

static TArray<FString> ParseCommaSeparated(const FString& Input)
{
	TArray<FString> Result;
	Input.ParseIntoArray(Result, TEXT(","), true);
	for (FString& Path : Result)
	{
		Path.TrimStartAndEndInline();
	}
	return Result;
}

bool UUCLISourceControlLibrary::CheckOutFiles(const FString& FilePaths)
{
	ISourceControlProvider& SCC = ISourceControlModule::Get().GetProvider();
	if (!SCC.IsEnabled())
	{
		return UCLI_BOOL_FAIL("Source control is not enabled")
			.Hint("Ensure source control is enabled in Editor Preferences > Source Control");
	}

	TArray<FString> Paths = ParseCommaSeparated(FilePaths);
	if (Paths.Num() == 0)
	{
		return UCLI_BOOL_FAIL("No file paths provided")
			.Hint("Provide comma-separated file paths, e.g. /Game/MyAsset,/Game/OtherAsset");
	}

	// Convert content paths to full file paths if needed
	TArray<FString> AbsolutePaths;
	for (const FString& Path : Paths)
	{
		FString FullPath = Path;
		if (Path.StartsWith(TEXT("/")))
		{
			// Content path — convert to disk path
			FString DiskPath = FPackageName::LongPackageNameToFilename(Path, FPackageName::GetAssetPackageExtension());
			if (!DiskPath.IsEmpty())
			{
				FullPath = FPaths::ConvertRelativePathToFull(DiskPath);
			}
		}
		AbsolutePaths.Add(FullPath);
	}

	ECommandResult::Type Result = SCC.Execute(ISourceControlOperation::Create<FCheckOut>(), AbsolutePaths);

	if (Result == ECommandResult::Succeeded)
	{
		UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Checked out %d file(s)"), AbsolutePaths.Num());
		return UCLI_BOOL_OK();
	}

	return UCLI_BOOL_FAIL("Failed to check out files")
		.Hint("Ensure source control is enabled in Editor Preferences > Source Control and the files are not already checked out by another user");
}

bool UUCLISourceControlLibrary::RevertFiles(const FString& FilePaths)
{
	ISourceControlProvider& SCC = ISourceControlModule::Get().GetProvider();
	if (!SCC.IsEnabled())
	{
		return UCLI_BOOL_FAIL("Source control is not enabled")
			.Hint("Ensure source control is enabled in Editor Preferences > Source Control");
	}

	TArray<FString> Paths = ParseCommaSeparated(FilePaths);
	if (Paths.Num() == 0)
	{
		return UCLI_BOOL_FAIL("No file paths provided")
			.Hint("Provide comma-separated file paths, e.g. /Game/MyAsset,/Game/OtherAsset");
	}

	TArray<FString> AbsolutePaths;
	for (const FString& Path : Paths)
	{
		FString FullPath = Path;
		if (Path.StartsWith(TEXT("/")))
		{
			FString DiskPath = FPackageName::LongPackageNameToFilename(Path, FPackageName::GetAssetPackageExtension());
			if (!DiskPath.IsEmpty())
			{
				FullPath = FPaths::ConvertRelativePathToFull(DiskPath);
			}
		}
		AbsolutePaths.Add(FullPath);
	}

	ECommandResult::Type Result = SCC.Execute(ISourceControlOperation::Create<FRevert>(), AbsolutePaths);

	if (Result == ECommandResult::Succeeded)
	{
		UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Reverted %d file(s)"), AbsolutePaths.Num());
		return UCLI_BOOL_OK();
	}

	return UCLI_BOOL_FAIL("Failed to revert files")
		.Hint("Ensure source control is enabled in Editor Preferences > Source Control and the files are checked out");
}

FString UUCLISourceControlLibrary::GetFileStatus(const FString& FilePath)
{
	ISourceControlProvider& SCC = ISourceControlModule::Get().GetProvider();
	if (!SCC.IsEnabled())
	{
		return UCLI_FAIL("Source control is not enabled")
			.Hint("Ensure source control is enabled in Editor Preferences > Source Control");
	}

	FString FullPath = FilePath;
	if (FilePath.StartsWith(TEXT("/")))
	{
		FString DiskPath = FPackageName::LongPackageNameToFilename(FilePath, FPackageName::GetAssetPackageExtension());
		if (!DiskPath.IsEmpty())
		{
			FullPath = FPaths::ConvertRelativePathToFull(DiskPath);
		}
	}

	FSourceControlStatePtr State = SCC.GetState(FullPath, EStateCacheUsage::ForceUpdate);
	if (!State.IsValid())
	{
		return UCLI_FAIL("Could not get file state for %s", *FilePath)
			.Hint("Ensure the file path is valid and source control is connected");
	}

	FString StatusStr;
	if (State->IsCheckedOut())
		StatusStr = TEXT("CheckedOut");
	else if (State->IsAdded())
		StatusStr = TEXT("Added");
	else if (State->IsDeleted())
		StatusStr = TEXT("Deleted");
	else if (State->IsModified())
		StatusStr = TEXT("Modified");
	else if (State->CanCheckout())
		StatusStr = TEXT("ReadOnly");
	else if (State->IsSourceControlled())
		StatusStr = TEXT("Controlled");
	else
		StatusStr = TEXT("NotControlled");

	bool bCheckedOutOther = State->IsCheckedOutOther();

	FString Json = FString::Printf(
		TEXT("{\"path\":\"%s\",\"status\":\"%s\",\"isCheckedOutByOther\":%s,\"isCurrent\":%s,\"isSourceControlled\":%s}"),
		*FullPath,
		*StatusStr,
		bCheckedOutOther ? TEXT("true") : TEXT("false"),
		State->IsCurrent() ? TEXT("true") : TEXT("false"),
		State->IsSourceControlled() ? TEXT("true") : TEXT("false")
	);

	return UCLI_OK(Json);
}

bool UUCLISourceControlLibrary::MarkForAdd(const FString& FilePaths)
{
	ISourceControlProvider& SCC = ISourceControlModule::Get().GetProvider();
	if (!SCC.IsEnabled())
	{
		return UCLI_BOOL_FAIL("Source control is not enabled")
			.Hint("Ensure source control is enabled in Editor Preferences > Source Control");
	}

	TArray<FString> Paths = ParseCommaSeparated(FilePaths);
	if (Paths.Num() == 0)
	{
		return UCLI_BOOL_FAIL("No file paths provided")
			.Hint("Provide comma-separated file paths, e.g. /Game/MyAsset,/Game/OtherAsset");
	}

	TArray<FString> AbsolutePaths;
	for (const FString& Path : Paths)
	{
		FString FullPath = Path;
		if (Path.StartsWith(TEXT("/")))
		{
			FString DiskPath = FPackageName::LongPackageNameToFilename(Path, FPackageName::GetAssetPackageExtension());
			if (!DiskPath.IsEmpty())
			{
				FullPath = FPaths::ConvertRelativePathToFull(DiskPath);
			}
		}
		AbsolutePaths.Add(FullPath);
	}

	ECommandResult::Type Result = SCC.Execute(ISourceControlOperation::Create<FMarkForAdd>(), AbsolutePaths);

	if (Result == ECommandResult::Succeeded)
	{
		UE_LOG(LogTemp, Log, TEXT("UCLIBridge: Marked %d file(s) for add"), AbsolutePaths.Num());
		return UCLI_BOOL_OK();
	}

	return UCLI_BOOL_FAIL("Failed to mark files for add")
		.Hint("Ensure source control is enabled in Editor Preferences > Source Control and the files exist on disk");
}
