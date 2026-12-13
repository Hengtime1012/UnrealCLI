import math

import unreal

MESH = "/Game/Characters/Mannequins/Meshes/SKM_Quinn_Simple"
SOCKET = "Backpack"
BONE = "spine_05"
LOCATION = (0.0, 20.0, 5.0)
ROTATION = unreal.Rotator(roll=0.0, pitch=0.0, yaw=90.0)


def _degrees_apart(a, b):
    """Angle between two rotations, so equivalent rotator spellings compare equal."""
    qa, qb = a.quaternion(), b.quaternion()
    dot = abs(qa.x * qb.x + qa.y * qb.y + qa.z * qb.z + qa.w * qb.w)
    return math.degrees(2.0 * math.acos(min(1.0, dot)))


def check(answer):
    mesh = unreal.load_asset(MESH)
    if not isinstance(mesh, unreal.SkeletalMesh):
        return False, "SKM_Quinn_Simple is missing or is not a skeletal mesh"
    # Finds a socket on the mesh or on its skeleton; names compare without case.
    socket = mesh.find_socket(SOCKET)
    if socket is None:
        return False, "SKM_Quinn_Simple has no socket named Backpack"
    bone = str(socket.get_editor_property("bone_name"))
    if bone.lower() != BONE:
        return False, f"the Backpack socket is attached to {bone}, not {BONE}"
    where = socket.get_editor_property("relative_location")
    got = (where.x, where.y, where.z)
    if any(abs(g - w) > 0.05 for g, w in zip(got, LOCATION)):
        return False, "the Backpack socket is at X {:.2f}, Y {:.2f}, Z {:.2f}".format(*got)
    turn = socket.get_editor_property("relative_rotation")
    apart = _degrees_apart(turn, ROTATION)
    if apart > 0.1:
        return False, f"the Backpack socket's rotation is pitch {turn.pitch:.2f}, yaw {turn.yaw:.2f}, roll {turn.roll:.2f}"
    scale = socket.get_editor_property("relative_scale")
    if any(abs(s - 1.0) > 0.001 for s in (scale.x, scale.y, scale.z)):
        return False, f"the Backpack socket's scale changed to {scale.x:.3f}, {scale.y:.3f}, {scale.z:.3f}"
    owner = socket.get_outer()
    where_from = "the mesh" if owner == mesh else "its skeleton"
    return True, f"Backpack is on {BONE} at 0, 20, 5 with yaw 90 (socket on {where_from})"
