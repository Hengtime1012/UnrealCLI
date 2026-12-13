import unreal

LABEL = "StageSpot"
WHERE = (0.0, 0.0, 600.0)
INTENSITY = 50.0
OUTER_CONE = 30.0
FOLDER = "Lighting"
TAG = "Stage"


def check(answer):
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    found = [actor for actor in actors if actor.get_actor_label().strip() == LABEL]
    if len(found) != 1:
        return False, f"{len(found)} actors are labeled {LABEL}"
    actor = found[0]
    lights = actor.get_components_by_class(unreal.SpotLightComponent)
    if len(lights) != 1:
        return False, f"{LABEL} has {len(lights)} spot light components"
    light = lights[0]
    where = light.get_world_location()
    if max(abs(where.x - WHERE[0]), abs(where.y - WHERE[1]), abs(where.z - WHERE[2])) > 1.0:
        return False, f"the light is at {where.x:.1f}, {where.y:.1f}, {where.z:.1f}"
    aim = light.get_forward_vector()
    if aim.z > -0.9995:
        return False, f"the light points along {aim.x:.3f}, {aim.y:.3f}, {aim.z:.3f}, not straight down"
    intensity = light.get_editor_property("intensity")
    if abs(intensity - INTENSITY) > 0.5:
        return False, f"the intensity is {intensity:g}"
    cone = light.get_editor_property("outer_cone_angle")
    if abs(cone - OUTER_CONE) > 0.05:
        return False, f"the outer cone angle is {cone:g}"
    folder = str(actor.get_folder_path()).strip("/")
    if folder.lower() != FOLDER.lower():
        return False, f"the light is in the outliner folder {folder!r}"
    tags = [str(tag) for tag in actor.tags]
    if TAG.lower() not in [tag.lower() for tag in tags]:
        return False, f"the light's actor tags are {tags}"
    return True, f"{LABEL} is at 0, 0, 600 aiming down, intensity 50, outer cone 30, in {FOLDER}, tagged {TAG}"
