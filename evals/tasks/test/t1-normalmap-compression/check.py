import unreal

TEXTURE = "/Game/Characters/Mannequins/Textures/Manny/T_Manny_02_N"


def check(answer):
    texture = unreal.load_asset(TEXTURE)
    if not isinstance(texture, unreal.Texture2D):
        return False, "T_Manny_02_N is missing or is no longer a 2D texture"
    setting = texture.get_editor_property("compression_settings")
    if setting != unreal.TextureCompressionSettings.TC_NORMALMAP:
        return False, f"T_Manny_02_N's compression is {getattr(setting, 'name', setting)}, not Normalmap"
    return True, "T_Manny_02_N uses Normalmap compression"
