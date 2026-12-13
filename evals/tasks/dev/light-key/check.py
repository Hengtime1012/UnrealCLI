import unreal


def check(answer):
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    lights = [actor for actor in actors if isinstance(actor, unreal.PointLight) and actor.get_actor_label() == "KeyLight"]
    if len(lights) != 1:
        return False, f"{len(lights)} point lights are labeled KeyLight"
    light = lights[0]
    where = light.get_actor_location()
    if abs(where.x) > 1 or abs(where.y) > 1 or abs(where.z - 500) > 1:
        return False, f"the light is at {where.x:.0f}, {where.y:.0f}, {where.z:.0f}"
    intensity = light.point_light_component.get_editor_property("intensity")
    if abs(intensity - 8000) > 1:
        return False, f"the intensity is {intensity:.0f}"
    return True, "one KeyLight at 0, 0, 500 with intensity 8000"
