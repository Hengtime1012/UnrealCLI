import unreal

TARGET = "/Game/Characters/Mannequins/Materials/Quinn/MI_Quinn_Red"
PARENT = "/Game/Characters/Mannequins/Materials/Quinn/MI_Quinn_01"
TEXTURE = "/Game/Characters/Mannequins/Textures/Quinn/T_Quinn_02_D"
TINT = (0.8, 0.05, 0.05)
TOLERANCE = 0.01
LIBRARY = unreal.MaterialEditingLibrary


def _package(obj):
    """The package path of an asset ('/Game/A/B.B' becomes '/game/a/b'), or '' for none."""
    return obj.get_path_name().split(".")[0].lower() if obj else ""


def _own(entries, name):
    """The value this instance itself overrides for a parameter, or None (names are case-insensitive)."""
    for entry in entries:
        if str(entry.parameter_info.name).lower() == name.lower():
            return entry.parameter_value
    return None


def _is_tint(color):
    return color is not None and all(abs(have - want) <= TOLERANCE for have, want in zip((color.r, color.g, color.b), TINT))


def check(answer):
    instance = unreal.load_asset(TARGET)
    if instance is None:
        return False, "there is no asset at " + TARGET
    if not isinstance(instance, unreal.MaterialInstanceConstant):
        return False, f"MI_Quinn_Red is a {instance.get_class().get_name()}, not a material instance"
    parent = instance.get_editor_property("parent")
    if _package(parent) != PARENT.lower():
        return False, "the parent of MI_Quinn_Red is " + (parent.get_path_name() if parent else "empty")
    if not _is_tint(_own(instance.get_editor_property("vector_parameter_values"), "Paint Tint")):
        return False, "MI_Quinn_Red does not override Paint Tint with 0.8, 0.05, 0.05"
    tint = LIBRARY.get_material_instance_vector_parameter_value(instance, "Paint Tint")
    if not _is_tint(tint):
        return False, f"the Paint Tint of MI_Quinn_Red is {tint.r:.3f}, {tint.g:.3f}, {tint.b:.3f}"
    if _package(_own(instance.get_editor_property("texture_parameter_values"), "Base Texture")) != TEXTURE.lower():
        return False, "MI_Quinn_Red does not override Base Texture with T_Quinn_02_D"
    texture = LIBRARY.get_material_instance_texture_parameter_value(instance, "Base Texture")
    if _package(texture) != TEXTURE.lower():
        return False, "the Base Texture of MI_Quinn_Red is " + (texture.get_path_name() if texture else "empty")
    # The edits belong on the new instance: MI_Quinn_01 (and with it MI_Quinn_02) keeps its own look.
    if _is_tint(LIBRARY.get_material_instance_vector_parameter_value(parent, "Paint Tint")):
        return False, "MI_Quinn_01 itself was given the red Paint Tint"
    if _package(LIBRARY.get_material_instance_texture_parameter_value(parent, "Base Texture")) == TEXTURE.lower():
        return False, "MI_Quinn_01 itself was given T_Quinn_02_D"
    return True, "MI_Quinn_Red is a child of MI_Quinn_01 with a red Paint Tint and T_Quinn_02_D as its Base Texture"
