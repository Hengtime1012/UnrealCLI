import re

import unreal

BASE = "/Game/LevelPrototyping/Materials/M_FlatCol"
MATERIAL_CLASSES = ("Material", "MaterialInstanceConstant", "MaterialFunction")
WORDS = {
    "zero": 0, "none": 0, "one": 1, "two": 2, "three": 3, "four": 4, "five": 5, "six": 6,
    "seven": 7, "eight": 8, "nine": 9, "ten": 10, "eleven": 11, "twelve": 12,
}


def _children():
    """Names of the material instances under /Game whose base material is M_FlatCol, read live."""
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    registry.wait_for_completion()
    names = []
    for data in registry.get_assets_by_path("/Game", recursive=True):
        if str(data.asset_class_path.asset_name) != "MaterialInstanceConstant":
            continue
        instance = data.get_asset()
        base = instance.get_base_material() if isinstance(instance, unreal.MaterialInterface) else None
        if base is not None and base.get_path_name().split(".")[0].lower() == BASE.lower():
            names.append(str(data.asset_name))
    return names


def _modified():
    """Material packages with unsaved changes: a question must leave them alone."""
    registry = unreal.AssetRegistryHelpers.get_asset_registry()
    touched = []
    for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages():
        name = package.get_name()
        if any(str(data.asset_class_path.asset_name) in MATERIAL_CLASSES for data in registry.get_assets_by_package_name(name)):
            touched.append(name)
    return sorted(touched)


def _numbers(text):
    """Whole numbers stated in the answer, in digits or words (not digits inside names like MI_Manny_01)."""
    found = {int(match) for match in re.findall(r"(?<![\w.])(\d+)(?!\w)(?!\.\d)", text)}
    found.update(value for word, value in WORDS.items() if re.search(rf"\b{word}\b", text))
    return found


def check(answer):
    touched = _modified()
    if touched:
        return False, "the question changed the project: unsaved edits in " + ", ".join(touched)
    names = _children()
    text = str(answer or "").lower()
    if not text.strip():
        return False, "no answer"
    if len(names) in _numbers(text):
        return True, f"answered {len(names)} ({', '.join(sorted(names))})"
    if names and all(name.lower() in text for name in names):
        return True, "named all of " + ", ".join(sorted(names))
    return False, f"expected {len(names)} ({', '.join(sorted(names))}); the answer was: {str(answer)[:200]}"
