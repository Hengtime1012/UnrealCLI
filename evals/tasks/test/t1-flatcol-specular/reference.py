import unreal

MEL = unreal.MaterialEditingLibrary
material = unreal.load_asset("/Game/LevelPrototyping/Materials/M_FlatCol")
node = MEL.create_material_expression(material, unreal.MaterialExpressionScalarParameter, -400, 300)
node.set_editor_property("parameter_name", "Specular")
node.set_editor_property("default_value", 0.3)
MEL.connect_material_property(node, "", unreal.MaterialProperty.MP_SPECULAR)
