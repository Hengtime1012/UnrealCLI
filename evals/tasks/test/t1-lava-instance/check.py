import unreal

MEL = unreal.MaterialEditingLibrary
INSTANCE = "/Game/Variant_Combat/Materials/MI_Lava_Blue"
PARENT = "/Game/Variant_Combat/Materials/M_Lava.M_Lava"
COLOR = (0.0, 0.2, 1.0)
EMISSIVE = 12.0
TOLERANCE = 0.01


def _overridden(entries, name):
    """True when the instance itself overrides the parameter (not just inheriting it)."""
    return any(str(entry.parameter_info.name).lower() == name.lower() for entry in entries)


def check(answer):
    instance = unreal.load_asset(INSTANCE)
    if instance is None:
        return False, "there is no MI_Lava_Blue in /Game/Variant_Combat/Materials"
    if not isinstance(instance, unreal.MaterialInstanceConstant):
        return False, f"MI_Lava_Blue is a {instance.get_class().get_name()}, not a material instance"
    parent = instance.get_editor_property("parent")
    if parent is None or parent.get_path_name() != PARENT:
        return False, f"MI_Lava_Blue's parent is {parent.get_path_name() if parent else 'not set'}, not M_Lava"

    if not _overridden(instance.get_editor_property("vector_parameter_values"), "Base Color"):
        return False, "MI_Lava_Blue does not override Base Color"
    color = MEL.get_material_instance_vector_parameter_value(instance, "Base Color")
    rgb = (color.r, color.g, color.b)
    if any(abs(got - want) > TOLERANCE for got, want in zip(rgb, COLOR)):
        return False, "Base Color is R {:.3f}, G {:.3f}, B {:.3f}, not R 0, G 0.2, B 1".format(*rgb)

    if not _overridden(instance.get_editor_property("scalar_parameter_values"), "Emissive"):
        return False, "MI_Lava_Blue does not override Emissive (it still has the parent's value)"
    emissive = MEL.get_material_instance_scalar_parameter_value(instance, "Emissive")
    if abs(emissive - EMISSIVE) > TOLERANCE:
        return False, f"Emissive is {emissive:.3f}, not 12"
    return True, "MI_Lava_Blue is an instance of M_Lava with Base Color 0, 0.2, 1 and Emissive 12"
