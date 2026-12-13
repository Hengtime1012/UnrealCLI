import unreal


def check(answer):
    actors = unreal.get_editor_subsystem(unreal.EditorActorSubsystem).get_all_level_actors()
    cubes = [actor for actor in actors if actor.get_actor_label() == "SM_Cube7"]
    if len(cubes) != 1:
        return False, f"{len(cubes)} actors are labeled SM_Cube7"
    cube = cubes[0]
    meshes = [mesh for mesh in cube.get_components_by_class(unreal.StaticMeshComponent) if mesh.get_editor_property("static_mesh")]
    if not meshes:
        return False, "SM_Cube7 has no static mesh left to show"
    # In game: either the actor is hidden in game, or every mesh component is.
    actor_hidden = bool(cube.get_editor_property("hidden"))
    components_hidden = all(mesh.get_editor_property("hidden_in_game") for mesh in meshes)
    if not (actor_hidden or components_hidden):
        return False, "SM_Cube7 still renders in game: neither the actor nor its mesh component is hidden in game"
    # In the editor: not hidden in the outliner or viewport, and the mesh is not switched off.
    if cube.is_hidden_ed() or cube.is_temporarily_hidden_in_editor():
        return False, "SM_Cube7 is hidden in the editor"
    if not all(mesh.get_editor_property("visible") for mesh in meshes):
        return False, "the mesh component of SM_Cube7 is switched off, so it is invisible in the editor too"
    how = "the actor" if actor_hidden else "its mesh component"
    return True, f"SM_Cube7 is hidden in game through {how} and still visible in the editor"
