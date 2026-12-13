import re

import unreal

MESH = "/Game/LevelPrototyping/Meshes/SM_ChamferCube"
PARAMETER = "Roughness"
TOLERANCE = 0.0025  # accepts the value rounded to two decimals
NUMBER = re.compile(r"(?<![\w.])[-+]?(?:\d+\.\d*|\.\d+|\d+)(?!\w)")


def numbers_in(answer):
    found = []
    for match in NUMBER.finditer(str(answer or "")):
        try:
            found.append(float(match.group(0)))
        except ValueError:
            pass
    return found


def _material_chain(material):
    """The material and every parent above it."""
    chain = []
    while material is not None and material not in chain:
        chain.append(material)
        material = material.get_editor_property("parent") if isinstance(material, unreal.MaterialInstance) else None
    return chain


def _effective(material):
    """The value the material uses for the parameter, or None if it has no such parameter."""
    library = unreal.MaterialEditingLibrary
    if PARAMETER not in [str(name) for name in library.get_scalar_parameter_names(material)]:
        return None
    if isinstance(material, unreal.MaterialInstance):
        return float(library.get_material_instance_scalar_parameter_value(material, PARAMETER))
    base = material.get_base_material() if hasattr(material, "get_base_material") else material
    return float(library.get_material_default_scalar_parameter_value(base, PARAMETER))


def check(answer):
    # Read what the task left unsaved before this check loads anything itself.
    dirty_now = {package.get_name() for package in unreal.EditorLoadingAndSavingUtils.get_dirty_content_packages()}
    mesh = unreal.load_asset(MESH)
    if mesh is None:
        return False, f"{MESH} is missing from the project"
    materials = [slot.get_editor_property("material_interface") for slot in mesh.get_editor_property("static_materials")]
    materials = [material for material in materials if material is not None]
    if not materials:
        return False, f"{MESH} has no material; the project is not as expected"
    watched = {MESH}
    for material in materials:
        watched.update(link.get_outermost().get_name() for link in _material_chain(material))
    changed = sorted(dirty_now & watched)
    if changed:
        return False, f"the question was read-only, but these assets were changed: {', '.join(changed)}"

    expected = sorted({round(value, 4) for value in (_effective(material) for material in materials) if value is not None})
    if not expected:
        return False, f"no material on {MESH} has a {PARAMETER} parameter; the project is not as expected"
    stated = numbers_in(answer)
    missing = [value for value in expected if not any(abs(number - value) <= TOLERANCE for number in stated)]
    if missing:
        return False, f"expected {PARAMETER} {', '.join(f'{value:g}' for value in expected)}; the answer states {stated[:6] or 'no number'}"
    return True, f"the answer states {PARAMETER} {', '.join(f'{value:g}' for value in expected)}"
