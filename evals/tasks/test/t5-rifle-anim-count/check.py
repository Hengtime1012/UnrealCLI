import re

import unreal

FOLDER = "/Game/Characters/Mannequins/Anims/Rifle"

SMALL = {
    "zero": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6, "seven": 7, "eight": 8, "nine": 9,
    "ten": 10, "eleven": 11, "twelve": 12, "thirteen": 13, "fourteen": 14, "fifteen": 15, "sixteen": 16,
    "seventeen": 17, "eighteen": 18, "nineteen": 19,
}
TENS = {"twenty": 20, "thirty": 30, "forty": 40, "fifty": 50, "sixty": 60, "seventy": 70, "eighty": 80, "ninety": 90}
WHOLE = re.compile(r"(?<![\w.])(\d+)(?:\.0+)?(?!\w|\.\d)")
WORDS = re.compile(r"\b(" + "|".join(TENS) + r")(?:[\s-]+(" + "|".join(k for k in SMALL if 0 < SMALL[k] < 10) + r"))?\b|\b(" + "|".join(SMALL) + r")\b")


def counts_in(answer):
    """Every whole number the answer states, in digits or in words."""
    text = str(answer or "").lower()
    found = [int(match.group(1)) for match in WHOLE.finditer(text)]
    for match in WORDS.finditer(text):
        if match.group(1):
            found.append(TENS[match.group(1)] + (SMALL[match.group(2)] if match.group(2) else 0))
        else:
            found.append(SMALL[match.group(3)])
    return found


def check(answer):
    # Read what the task left unsaved before this check touches anything.
    changed = sorted(
        package.get_name()
        for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()
        if package.get_name().startswith(FOLDER + "/")
    )
    if changed:
        return False, f"the question was read-only, but assets in the folder were changed: {', '.join(changed[:5])}"
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    try:
        registry.wait_for_completion()
    except Exception:
        pass
    found = registry.get_assets(
        unreal.ARFilter(
            package_paths=[FOLDER],
            recursive_paths=True,
            class_paths=[unreal.TopLevelAssetPath("/Script/Engine", "AnimSequence")],
            recursive_classes=True,
        )
    )
    expected = len(found)
    if expected == 0:
        return False, f"{FOLDER} holds no animation sequences; the project is not as expected"
    stated = counts_in(answer)
    if expected not in stated:
        return False, f"expected {expected}; the answer states {stated[:6] or 'no number'}"
    return True, f"the answer states {expected}"
