import unreal

# Same settings as the reference; the spawn call aimed the light up instead of down.
actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
light = [actor for actor in actors if actor.get_actor_label() == "StageSpot"][0]
component = light.get_component_by_class(unreal.SpotLightComponent)
component.set_editor_property("intensity", 50.0)
component.set_editor_property("outer_cone_angle", 30.0)
light.set_folder_path("Lighting")
light.set_editor_property("tags", list(light.tags) + [unreal.Name("Stage")])
