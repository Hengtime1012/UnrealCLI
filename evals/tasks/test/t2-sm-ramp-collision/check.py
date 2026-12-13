import unreal

MESH = "/Game/LevelPrototyping/Meshes/SM_Ramp"


def check(answer):
    mesh = unreal.load_asset(MESH)
    if not isinstance(mesh, unreal.StaticMesh):
        return False, "SM_Ramp is missing or is not a static mesh"
    setup = mesh.get_editor_property("body_setup")
    if setup is None:
        return False, "SM_Ramp has no collision setup"
    flag = setup.get_editor_property("collision_trace_flag")
    if flag != unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE:
        return False, f"SM_Ramp's collision complexity is {flag}"
    return True, "SM_Ramp uses its complex collision as simple"
