import unreal

MESH = "/Game/LevelPrototyping/Interactable/JumpPad/Assets/Meshes/SM_CircularBand"
INSTANCE = "/Game/LevelPrototyping/Interactable/JumpPad/Assets/Materials/MI_GlowNT"
ORANGE = (1.0, 0.35, 0.0)
TOLERANCE = 0.01


def _package(obj):
    """The package path of an asset ('/Game/A/B.B' becomes '/game/a/b'), or '' for none."""
    return obj.get_path_name().split(".")[0].lower() if obj else ""


def _is_orange(color):
    return color is not None and all(abs(have - want) <= TOLERANCE for have, want in zip((color.r, color.g, color.b), ORANGE))


def check(answer):
    mesh = unreal.load_asset(MESH)
    instance = unreal.load_asset(INSTANCE)
    if not isinstance(mesh, unreal.StaticMesh) or not isinstance(instance, unreal.MaterialInstanceConstant):
        return False, "SM_CircularBand or MI_GlowNT is missing"
    slots = mesh.get_editor_property("static_materials")
    if not slots:
        return False, "SM_CircularBand has no material slots"
    for slot in slots:
        material = slot.get_editor_property("material_interface")
        if _package(material) != INSTANCE.lower():
            used = material.get_path_name() if material else "no material"
            return False, f"slot {slot.get_editor_property('material_slot_name')} of SM_CircularBand uses {used}"
    own = None
    for entry in instance.get_editor_property("vector_parameter_values"):
        if str(entry.parameter_info.name).lower() == "color":
            own = entry.parameter_value
    if not _is_orange(own):
        return False, "MI_GlowNT does not override Color with 1, 0.35, 0"
    color = unreal.MaterialEditingLibrary.get_material_instance_vector_parameter_value(instance, "Color")
    if not _is_orange(color):
        return False, f"the Color of MI_GlowNT is {color.r:.3f}, {color.g:.3f}, {color.b:.3f}"
    return True, "SM_CircularBand uses MI_GlowNT, whose Color is orange"
