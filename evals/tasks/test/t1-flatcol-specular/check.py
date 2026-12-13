import unreal

MEL = unreal.MaterialEditingLibrary
MATERIAL = "/Game/LevelPrototyping/Materials/M_FlatCol"
DEFAULT = 0.3
# The inputs the material already drives must keep their parameters.
KEEP = (
    ("MP_BASE_COLOR", "Base Color", unreal.MaterialExpressionVectorParameter),
    ("MP_METALLIC", "Metallic", unreal.MaterialExpressionScalarParameter),
    ("MP_ROUGHNESS", "Roughness", unreal.MaterialExpressionScalarParameter),
)


def _input(material, prop):
    """The node feeding a material input, looking through plain reroute nodes."""
    node = MEL.get_material_property_input_node(material, getattr(unreal.MaterialProperty, prop))
    for _ in range(16):
        if not isinstance(node, unreal.MaterialExpressionReroute):
            break
        sources = MEL.get_inputs_for_material_expression(material, node)
        node = sources[0] if sources else None
    return node


def check(answer):
    material = unreal.load_asset(MATERIAL)
    if not isinstance(material, unreal.Material):
        return False, "M_FlatCol is missing"
    node = _input(material, "MP_SPECULAR")
    if node is None:
        return False, "nothing is connected to M_FlatCol's Specular input"
    if not isinstance(node, unreal.MaterialExpressionScalarParameter):
        return False, f"Specular is driven by a {node.get_class().get_name()}, not a scalar parameter"
    name = str(node.get_editor_property("parameter_name")).strip()
    if name.lower() != "specular":
        return False, f"the scalar parameter on Specular is named {name!r}, not Specular"
    default = node.get_editor_property("default_value")
    if abs(default - DEFAULT) > 0.001:
        return False, f"the Specular parameter's default value is {default:.3f}, not 0.3"
    for prop, parameter, kind in KEEP:
        other = _input(material, prop)
        if not isinstance(other, kind) or str(other.get_editor_property("parameter_name")) != parameter:
            return False, f"{prop} is no longer driven by the {parameter} parameter"
    return True, "M_FlatCol's Specular input is a scalar parameter named Specular with default 0.3"
