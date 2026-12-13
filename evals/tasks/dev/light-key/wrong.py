import unreal

actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem)
light = actors.spawn_actor_from_class(unreal.PointLight, unreal.Vector(0.0, 0.0, 500.0))
light.set_actor_label("KeyLight")
