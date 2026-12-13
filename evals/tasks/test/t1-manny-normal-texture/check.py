import re

import unreal

MEL = unreal.MaterialEditingLibrary
INSTANCE = "/Game/Characters/Mannequins/Materials/Manny/MI_Manny_02_New"


def _chain(instance):
    """The instance followed by its parents, ending with the base material."""
    chain = [instance]
    current = instance
    while isinstance(current, unreal.MaterialInstance):
        current = current.get_editor_property("parent")
        if current is None or current in chain:
            break
        chain.append(current)
    return chain


def _names(text, name):
    """Whether the answer names the asset as a whole word (case-insensitive)."""
    return re.search(r"(?<![a-z0-9_])" + re.escape(name.lower()) + r"(?![a-z0-9_])", text) is not None


def check(answer):
    instance = unreal.load_asset(INSTANCE)
    if not isinstance(instance, unreal.MaterialInstanceConstant):
        return False, "MI_Manny_02_New is missing"
    chain = _chain(instance)
    base = chain[-1]
    if not isinstance(base, unreal.Material):
        return False, "MI_Manny_02_New has no base material"
    node = MEL.get_material_property_input_node(base, unreal.MaterialProperty.MP_NORMAL)
    if not isinstance(node, unreal.MaterialExpressionTextureSampleParameter):
        return False, "the base material's Normal input is no longer a texture parameter"
    texture = MEL.get_material_instance_texture_parameter_value(instance, node.get_editor_property("parameter_name"))
    if texture is None:
        return False, "MI_Manny_02_New has no texture on its normal-map parameter"
    truth = texture.get_name()

    # A question changes nothing: the instance, its parents and the texture must be unmodified.
    dirty = {package.get_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
    touched = sorted(dirty & {item.get_outermost().get_name() for item in chain + [texture]})
    if touched:
        return False, "the question asked for no changes, but these assets were modified: " + ", ".join(touched)

    if not _names(str(answer or "").lower(), truth):
        return False, f"the answer does not name {truth}"
    return True, f"the answer names {truth}"
