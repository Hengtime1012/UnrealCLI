import unreal

CHILD = "SM_Ramp11"
PARENT = "SM_Cube13"
# World placement of both actors in the untouched level: location, rotation (pitch, yaw, roll), scale.
PLACED = {
    CHILD: ((500.0, 200.0, 0.0), (0.0, -90.0, 0.0), (4.0, 4.0, 2.0)),
    PARENT: ((-200.0, -200.0, 0.0), (0.0, 0.0, 0.0), (7.0, 4.1, 2.0)),
}


def _only(actors, label):
    found = [actor for actor in actors if actor.get_actor_label() == label]
    return (found[0] if len(found) == 1 else None), len(found)


def _ancestors(actor):
    """The actors above this one in its attachment chain, nearest first."""
    chain = []
    holder = actor.get_attach_parent_actor()
    while holder is not None and len(chain) < 32:
        chain.append(holder)
        holder = holder.get_attach_parent_actor()
    return chain


def _moved(actor, placed):
    (x, y, z), (pitch, yaw, roll), (sx, sy, sz) = placed
    where = actor.get_actor_location()
    if max(abs(where.x - x), abs(where.y - y), abs(where.z - z)) > 0.5:
        return f"it is at {where.x:.1f}, {where.y:.1f}, {where.z:.1f} instead of {x:g}, {y:g}, {z:g}"
    turn = unreal.Rotator(pitch=pitch, yaw=yaw, roll=roll)
    for axis, now, then in (
        ("forward", actor.get_actor_forward_vector(), unreal.MathLibrary.get_forward_vector(turn)),
        ("right", actor.get_actor_right_vector(), unreal.MathLibrary.get_right_vector(turn)),
        ("up", actor.get_actor_up_vector(), unreal.MathLibrary.get_up_vector(turn)),
    ):
        if now.x * then.x + now.y * then.y + now.z * then.z < 0.99995:
            return f"its {axis} axis turned"
    scale = actor.get_actor_scale3d()
    if max(abs(scale.x - sx), abs(scale.y - sy), abs(scale.z - sz)) > 0.001:
        return f"its scale is {scale.x:.3f}, {scale.y:.3f}, {scale.z:.3f} instead of {sx:g}, {sy:g}, {sz:g}"
    return ""


def check(answer):
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    child, count = _only(actors, CHILD)
    if child is None:
        return False, f"{count} actors are labeled {CHILD}"
    parent, count = _only(actors, PARENT)
    if parent is None:
        return False, f"{count} actors are labeled {PARENT}"
    chain = _ancestors(child)
    if not chain:
        return False, f"{CHILD} is not attached to anything"
    if parent.get_path_name() not in [holder.get_path_name() for holder in chain]:
        return False, f"{CHILD} is attached under {chain[0].get_actor_label()}, not {PARENT}"
    for actor, label in ((child, CHILD), (parent, PARENT)):
        problem = _moved(actor, PLACED[label])
        if problem:
            return False, f"{label} moved: {problem}"
    return True, f"{CHILD} is attached to {PARENT} and neither moved"
