import unreal

LABEL = "SM_Cylinder"
RATE = 45.0  # degrees per second about the vertical axis, either direction
MOBILITY = {
    unreal.ComponentMobility.STATIC: "static",
    unreal.ComponentMobility.STATIONARY: "stationary",
    unreal.ComponentMobility.MOVABLE: "movable",
}


def check(answer):
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    found = [actor for actor in actors if actor.get_actor_label() == LABEL]
    if len(found) != 1:
        return False, f"{len(found)} actors are labeled {LABEL}"
    platform = found[0]
    root = platform.root_component
    if root is None:
        return False, f"{LABEL} has no root component"
    if root.mobility != unreal.ComponentMobility.MOVABLE:
        return False, f"{LABEL} is {MOBILITY.get(root.mobility, str(root.mobility))}, not movable"
    spinners = platform.get_components_by_class(unreal.RotatingMovementComponent)
    if len(spinners) != 1:
        return False, f"{LABEL} has {len(spinners)} rotating movement components"
    spinner = spinners[0]
    rate = spinner.get_editor_property("rotation_rate")
    if abs(abs(rate.yaw) - RATE) > 0.5 or abs(rate.pitch) > 0.5 or abs(rate.roll) > 0.5:
        return False, f"it turns at pitch {rate.pitch:g}, yaw {rate.yaw:g}, roll {rate.roll:g} degrees per second"
    if not spinner.get_editor_property("auto_activate"):
        return False, "the rotation does not start on its own"
    pivot = spinner.get_editor_property("pivot_translation")
    if max(abs(pivot.x), abs(pivot.y), abs(pivot.z)) > 1.0:
        return False, f"it turns around an offset pivot ({pivot.x:g}, {pivot.y:g}, {pivot.z:g}), not its own axis"
    driven = spinner.get_editor_property("updated_component")
    if driven is not None and driven.get_path_name() != root.get_path_name():
        return False, f"the rotation drives {driven.get_name()}, not the platform's root"
    if spinner.get_editor_property("rotation_in_local_space") and platform.get_actor_up_vector().z < 0.9995:
        return False, "the platform is tilted, so its own up axis is not vertical"
    return True, f"{LABEL} is movable and turns {rate.yaw:g} degrees per second about the vertical axis"
