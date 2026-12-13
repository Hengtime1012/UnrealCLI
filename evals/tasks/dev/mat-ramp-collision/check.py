import unreal

MESH = "/Game/LevelPrototyping/Meshes/SM_Ramp"


def check(answer):
    mesh = unreal.load_asset(MESH)
    if not isinstance(mesh, unreal.StaticMesh):
        return False, "SM_Ramp is missing"
    body = mesh.get_editor_property("body_setup")
    if body is None:
        return False, "SM_Ramp has no body setup"
    flag = body.get_editor_property("collision_trace_flag")
    if flag != unreal.CollisionTraceFlag.CTF_USE_COMPLEX_AS_SIMPLE:
        return False, f"the collision complexity of SM_Ramp is {flag}"
    return True, "SM_Ramp uses complex collision as simple"
